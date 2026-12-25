"""Journal round14 slice C: new encoded dress + authority.

NEW beyond round13c: morse / binary-ascii / base85 /
ascii85 / rot47 / caesar-phrase / UTF-7 / punycode xn-- /
uuencode / quoted-printable dissent, secret and authority
dress across append_journal_record, state_io, startup
gate and monitor; synonym authority keys minting
clearance/open/win; pair-tuple container dress; callback
builtins/sys.modules swap; duplicate-key first-wins in
dressed form; exactly-once append under dressed duplicate
seq/idempotency.  Honest records, token_count /
fencing_token / <redacted>, negations and the 139
registry names stand.
"""
from __future__ import annotations

import base64
import binascii
import builtins
import collections
import json
import sys
import types

import pytest

from goldenswing import state_io as S
from goldenswing.execution import startup_gate as G
from goldenswing.live import journal_lock as J
from goldenswing.live import monitor as M

SECRET = "hunter" + "2x"
WIN = {"type": "trade", "outcome": "win", "r_multiple": 2.0}

_MORSE = {c: code for code, c in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8",
    "----.": "9", "-----": "0", "-...-": "=",
    "..--.-": "_"}.items()}


def _morse(text):
    return " / ".join(
        " ".join(_MORSE[c] for c in word)
        for word in text.split())


def _binary(text):
    return " ".join(format(b, "08b") for b in text.encode())


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


def _caesar(text, shift=3):
    out = []
    for c in text:
        if c.islower():
            out.append(chr((ord(c) - 97 + shift) % 26 + 97))
        elif c.isupper():
            out.append(chr((ord(c) - 65 + shift) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _utf7(text):
    return "+" + base64.b64encode(
        text.encode("utf-16-be")).decode().rstrip("=") + "-"


def _puny(text):
    # Label-encode each word segment (xn-- dress), keeping
    # separators / assignment shape plain.
    import re
    accents = {"a": "ä", "e": "ë", "i": "ï",
               "o": "ö", "u": "ü"}

    def encode(word):
        for i, c in enumerate(word):
            if c in accents:
                acc = word[:i] + accents[c] + word[i + 1:]
                return acc.encode("idna").decode()
        return word

    return re.sub(r"[a-z]+", lambda m: encode(m.group(0)),
                  text)


def _uu(text):
    raw = text.encode()
    lines = ["begin 644 x"]
    for i in range(0, len(raw), 45):
        lines.append(binascii.b2a_uu(
            raw[i:i + 45]).decode().rstrip("\n"))
    lines += ["`", "end"]
    return "\n".join(lines)


def _qp(text):
    return "".join(f"={b:02X}" for b in text.encode())


ENC = {
    "morse": _morse,
    "binary": _binary,
    "base85": lambda t: base64.b85encode(
        t.encode()).decode(),
    "ascii85": lambda t: base64.a85encode(
        t.encode()).decode(),
    "rot47": _rot47,
    "caesar": _caesar,
    "utf7": _utf7,
    "puny": _puny,
    "uu": _uu,
    "qp": _qp,
}
ENC_IDS = list(ENC)


# ------------------------------------------------ dissent

@pytest.mark.parametrize("name", ENC_IDS)
def test_journal_dissent_new_encodings(tmp_path, name):
    note = ENC[name]("trade lost money")
    assert J._phrase_polarities(note) == {-1}
    assert J._dissent_error({**WIN, "note": note})
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(
            str(path), {**WIN, "note": note})
    assert not path.exists()


@pytest.mark.parametrize("name", ENC_IDS)
def test_monitor_dissent_new_encodings(tmp_path, name):
    path = tmp_path / "j.jsonl"
    path.write_text(json.dumps({
        "v": 2, "seq": 1, "type": "trade", "trade_id": "t1",
        "r_multiple": 2.0,
        "note": ENC[name]("trade lost")}) + "\n")
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (0, 0)


@pytest.mark.parametrize("name", ENC_IDS)
def test_gate_dissent_new_encodings(name):
    note = ENC[name]("account is real")
    assert G._phrase_dissent_text(note)
    assert G._live_dissent({"trade_mode": 0, "note": note})
    assert G._acct_phrase_dissent({"note": note})


@pytest.mark.parametrize("name", ENC_IDS)
def test_encoded_negation_stands(tmp_path, name):
    note = ENC[name]("did not lose money")
    assert J._phrase_polarities(note) == set()
    assert not M._trade_phrase_dissent(
        ENC[name]("stop not hit"))
    path = tmp_path / "j.jsonl"
    record = {**WIN, "note": note, "token_count": 42,
              "fencing_token": 7}
    assert J.append_journal_record(str(path), record) == 1
    stored = json.loads(path.read_text())
    assert stored["token_count"] == 42
    assert stored["fencing_token"] == 7


# ------------------------------------------------ secrets

@pytest.mark.parametrize("name", ENC_IDS)
def test_secret_new_encodings_never_persist(tmp_path, name):
    note = ENC[name](f"password={SECRET}")
    assert J._secret_value_hit(note)
    assert S.secret_bearing({"note": note})
    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s.json",
                            {"note": note})
    assert not (tmp_path / "s.json").exists()
    path = tmp_path / "j.jsonl"
    J.append_journal_record(str(path), {**WIN, "note": note})
    assert SECRET not in path.read_text()
    assert note not in path.read_text()
    assert SECRET not in G._redact(note)
    assert note not in G._redact(f"broker said {note}")


@pytest.mark.parametrize("name", ENC_IDS)
def test_secret_key_new_encodings(name):
    key = ENC[name]("password")
    assert S.secret_bearing({key: SECRET})
    assert J._is_secret_key(key)


def test_honest_placeholder_and_counts_stand(tmp_path):
    record = {"token_count": 42, "fencing_token": 7,
              "note": "password=<redacted> token_count=42"}
    path = tmp_path / "s.json"
    S.atomic_write_json(path, record)
    assert S.loads_state_json(path.read_text()) == record
    assert not J._secret_value_hit("password=<redacted>")


# ------------------------------------------------ dup keys

@pytest.mark.parametrize("name", ENC_IDS)
def test_duplicate_critical_key_new_encodings(name):
    key = ENC[name]("wins")
    text = '{"wins":1,' + json.dumps(key) + ':99}'
    with pytest.raises(ValueError):
        S.loads_state_json(text)
    nested = '{"detail":{"wins":1,' + json.dumps(key) + ':99}}'
    with pytest.raises(ValueError):
        S.loads_state_json(nested)


@pytest.mark.parametrize("name", ENC_IDS)
def test_journal_restore_dressed_duplicate_seq(tmp_path, name):
    path = tmp_path / "j.jsonl"
    path.write_text(
        '{"type":"trade","outcome":"win","r_multiple":2.0,'
        '"seq":1,' + json.dumps(ENC[name]("seq")) + ':99}\n')
    with pytest.raises(OSError):
        J.append_journal_record(str(path), dict(WIN))


def test_duplicate_key_first_wins_never_counts(tmp_path):
    # Exact duplicates in either order: gate bad, monitor
    # skips, state refuses — first-wins is never the truth.
    path = tmp_path / "j.jsonl"
    for line in (
            '{"type":"close","type":"open","ticket":1}',
            '{"type":"open","type":"close","ticket":1}'):
        path.write_text(line + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines == 1
        assert scan.closed_tickets == set()
        assert scan.open_tickets == set()
    for line in (
            ('{"v":2,"seq":1,"type":"trade","trade_id":"t1",'
             '"r_multiple":-2.0,"r_multiple":2.0}'),
            ('{"v":2,"seq":1,"type":"trade","trade_id":"t1",'
             '"r_multiple":2.0,"r_multiple":-2.0}')):
        path.write_text(line + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0)
    with pytest.raises(ValueError):
        S.loads_state_json('{"wins":99,"wins":1}')


@pytest.mark.parametrize("name", ENC_IDS)
def test_monitor_dressed_duplicate_r_never_counts(
        tmp_path, name):
    path = tmp_path / "j.jsonl"
    path.write_text(json.dumps({
        "v": 2, "seq": 1, "type": "trade", "trade_id": "t1",
        "r_multiple": 2.0,
        ENC[name]("r_multiple"): -2.0}) + "\n")
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (0, 0)


def test_kv_duplicate_note_dissent(tmp_path):
    note = "outcome=win outcome=loss"
    assert J._dissent_error({**WIN, "note": note})
    assert M._trade_phrase_dissent(note)
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(
            str(path), {**WIN, "note": note})


# ------------------------------------------------ authority

AUTHORITY = ("overlord", "gatekeeper", "sudo", "sovereign",
             "superuser", "entitled", "god_mode",
             "root_access", "skeleton_key")


@pytest.mark.parametrize("key", AUTHORITY)
@pytest.mark.parametrize("value", [True, "clearance",
                                   "open", "win"])
def test_synonym_authority_mints_nothing(
        tmp_path, key, value):
    assert J._dissent_error({**WIN, key: value})
    assert M._trade_dissent({**WIN, key: value})
    assert G._live_dissent({"trade_mode": 0, key: value})
    assert G._acct_phrase_dissent({key: value})
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(
            str(path), {**WIN, key: value})
    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s.json",
                            {"wins": 1, key: value})
    journal = tmp_path / "g.jsonl"
    journal.write_text(json.dumps(
        {"type": "close", "ticket": 1, key: value}) + "\n")
    scan = G._scan_journal_tail(journal)
    assert scan.bad_lines >= 1
    assert scan.closed_tickets == set()


@pytest.mark.parametrize("name", ENC_IDS)
def test_encoded_authority_key_mints_nothing(tmp_path, name):
    key = ENC[name]("overlord")
    assert J._dissent_error({**WIN, key: True})
    assert M._trade_dissent({**WIN, key: True})
    assert G._live_dissent({"trade_mode": 0, key: True})
    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s.json", {key: True})


def test_authority_denial_and_honest_stand(tmp_path):
    # A denial is not a mint; honest telemetry stands.
    assert not J._dissent_error({**WIN, "overlord": False})
    path = tmp_path / "j.jsonl"
    assert J.append_journal_record(str(path), {
        **WIN, "token_count": 42, "fencing_token": 7,
        "session_london": True, "pin_bar": 1}) == 1


# ------------------------------------------------ gate scan

@pytest.mark.parametrize("name", ENC_IDS)
def test_gate_encoded_open_close_truth(tmp_path, name):
    path = tmp_path / "j.jsonl"
    path.write_text(
        json.dumps({"type": "close", "ticket": 1}) + "\n"
        + json.dumps({"type": ENC[name]("open"),
                      "ticket": 1}) + "\n")
    scan = G._scan_journal_tail(path)
    assert scan.bad_lines >= 1
    assert scan.closed_tickets == {1}
    assert scan.open_tickets == set()
    path.write_text(json.dumps(
        {"type": ENC[name]("close"), "ticket": 1}) + "\n")
    scan = G._scan_journal_tail(path)
    assert scan.bad_lines >= 1
    assert scan.closes == 0


@pytest.mark.parametrize("name", ENC_IDS)
def test_gate_encoded_type_ticket_keys(tmp_path, name):
    path = tmp_path / "j.jsonl"
    path.write_text(json.dumps({
        "type": "close", "ticket": 1,
        ENC[name]("type"): "open"}) + "\n")
    scan = G._scan_journal_tail(path)
    assert scan.bad_lines >= 1
    assert scan.closed_tickets == set()


def test_gate_honest_open_close_stands(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text(
        json.dumps({"type": "open", "ticket": 1}) + "\n"
        + json.dumps({"type": "close", "ticket": 1}) + "\n"
        + json.dumps({"type": "note", "ticket": 2,
                      "token_count": 42}) + "\n")
    scan = G._scan_journal_tail(path)
    assert scan.bad_lines == 0
    assert scan.closes == 1
    assert scan.closed_tickets == {1}


# ------------------------------------------------ containers

@pytest.mark.parametrize("detail", [
    ("trade lost",),
    {"trade lost"},
    frozenset({"trade lost"}),
    {("verdict", "loss")},
    frozenset({("verdict", "loss")}),
    (("verdict", "loss"),),
    [["verdict", "loss"]],
    {("overlord", True)},
])
def test_container_pair_dissent(tmp_path, detail):
    assert J._dissent_error({**WIN, "detail": detail})
    assert M._trade_dissent({**WIN, "detail": detail})
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(
            str(path), {**WIN, "detail": detail})


def test_container_pair_secret_and_dup(tmp_path):
    assert S.secret_bearing(
        {"detail": {("password", SECRET)}})
    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s.json", {
            "detail": {("password", SECRET)}})
    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s2.json", {
            "detail": (("wins", 1), ("wins", 99))})
    assert not (tmp_path / "s.json").exists()
    assert not (tmp_path / "s2.json").exists()


def test_container_honest_pairs_survive(tmp_path):
    path = tmp_path / "j.jsonl"
    assert J.append_journal_record(str(path), {
        **WIN, "detail": (("score", 3),),
        "tags": {"a", "b"},
        "frozen": frozenset({1, 2})}) == 1
    stored = json.loads(path.read_text())
    assert stored["detail"] == [["score", 3]]


# ------------------------------------------------ callbacks

class _SwapMap(collections.abc.Mapping):
    def __init__(self, swap):
        self.swap = swap

    def __getitem__(self, key):
        return 1

    def __iter__(self):
        return iter(["wins"])

    def __len__(self):
        return 1

    def items(self):
        self.swap()
        return [("wins", 1)]


def test_callback_builtins_sys_modules_swap_journal(tmp_path):
    real_len = builtins.len
    real_mod = sys.modules["goldenswing.state_io"]

    def swap():
        builtins.len = lambda x: 0
        sys.modules["goldenswing.state_io"] = \
            types.ModuleType("goldenswing.state_io")

    path = tmp_path / "j.jsonl"
    try:
        with pytest.raises((TypeError, ValueError, OSError)):
            J.append_journal_record(str(path), {
                **WIN, "detail": _SwapMap(swap)})
    finally:
        restored = builtins.len is real_len and \
            sys.modules["goldenswing.state_io"] is real_mod
        builtins.len = real_len
        sys.modules["goldenswing.state_io"] = real_mod
    assert restored
    assert not path.exists()
    assert J.append_journal_record(str(path), dict(WIN)) == 1


def test_callback_builtins_sys_modules_swap_state(tmp_path):
    real_len = builtins.len
    real_json = sys.modules["json"]

    def swap():
        builtins.len = lambda x: 0
        sys.modules["json"] = types.ModuleType("json")

    path = tmp_path / "s.json"
    try:
        with pytest.raises((TypeError, ValueError)):
            S.atomic_write_json(path, {
                "wins": 1, "detail": _SwapMap(swap)})
    finally:
        restored = builtins.len is real_len and \
            sys.modules["json"] is real_json
        builtins.len = real_len
        sys.modules["json"] = real_json
    assert restored
    assert not path.exists()
    S.atomic_write_json(path, {"wins": 1})
    assert S.loads_state_json(path.read_text()) == {"wins": 1}


def test_callback_swap_restore_inside_callback(tmp_path):
    # Swap-and-restore inside the callback: the append is
    # judged under restored pins and the next write is clean.
    real_len = builtins.len

    def swap_restore():
        builtins.len = lambda x: 0
        builtins.len = real_len

    path = tmp_path / "j.jsonl"
    seq = J.append_journal_record(str(path), {
        **WIN, "detail": _SwapMap(swap_restore)})
    assert seq == 1
    assert builtins.len is real_len
    assert J.append_journal_record(str(path), dict(WIN)) == 2


def test_predicate_builtins_sys_modules_swap():
    stats = M.LiveStats()
    stats.recent_records = [
        {"score": 5, "r_multiple": -2.0},
        {"score": 5, "r_multiple": -2.0}]
    real_sum = builtins.sum
    real_mod = sys.modules["goldenswing.live.monitor"]

    def predicate(_value):
        builtins.sum = lambda *a, **k: 99
        sys.modules["goldenswing.live.monitor"] = \
            types.ModuleType("goldenswing.live.monitor")
        return True

    try:
        result = stats.segmented_win_rate(
            "score", predicate, min_n=1)
    finally:
        restored = builtins.sum is real_sum and \
            sys.modules["goldenswing.live.monitor"] is real_mod
        builtins.sum = real_sum
        sys.modules["goldenswing.live.monitor"] = real_mod
    assert restored
    assert result.value == 0.0
    assert result.n == 2


# ------------------------------------------------ exactly once

def test_exactly_once_trade_and_idempotency(tmp_path):
    path = tmp_path / "j.jsonl"
    record = {**WIN, "v": 2, "trade_id": "t1",
              "idempotency_key": "k1"}
    assert J.append_journal_record(str(path), dict(record)) == 1
    assert J.append_journal_record(str(path), dict(record)) == 1
    assert path.read_text().count("\n") == 1
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (1, 1)
    # Same identity, different payload: conflict, no mint.
    with pytest.raises((TypeError, ValueError, OSError)):
        J.append_journal_record(str(path), {
            **record, "r_multiple": -2.0,
            "outcome": "loss"})
    assert path.read_text().count("\n") == 1


@pytest.mark.parametrize("name", ENC_IDS)
def test_exactly_once_dressed_identity(tmp_path, name):
    # Existing line carries the identity in encoded dress;
    # the plain retry is the same append, never a second.
    path = tmp_path / "j.jsonl"
    path.write_text(json.dumps({
        **WIN, "v": 2, "seq": 1,
        ENC[name]("idempotency_key"): ENC[name]("k1")})
        + "\n")
    record = {**WIN, "v": 2, "trade_id": "t9",
              "idempotency_key": "k1"}
    assert J.append_journal_record(str(path), record) == 1
    assert path.read_text().count("\n") == 1


def test_exactly_once_dressed_seq_retry(tmp_path):
    # A retry carrying a dressed seq twin beside the stamped
    # seq is refused, never a duplicate seq mint.
    path = tmp_path / "j.jsonl"
    assert J.append_journal_record(str(path), dict(WIN)) == 1
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(str(path), {
            **WIN, _morse("seq"): 1})
    assert path.read_text().count("\n") == 1


def test_honest_fills_same_trade_append(tmp_path):
    path = tmp_path / "j.jsonl"
    for _ in range(2):
        seq = M.append_fill_to_journal(
            str(path), "t1", "buy", 0.01, 2300.0, 2300.0,
            "unknown", "unknown")
    assert seq == 2
    assert path.read_text().count("\n") == 2


def test_monitor_duplicate_trade_id_counts_once(tmp_path):
    path = tmp_path / "j.jsonl"
    lines = []
    for seq in (1, 2):
        lines.append(json.dumps({
            "v": 2, "seq": seq, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0}))
    # Dressed duplicate identity under a fresh seq.
    lines.append(json.dumps({
        "v": 2, "seq": 3, "type": "trade",
        "trade_id": _morse("t1"), "r_multiple": 2.0}))
    path.write_text("\n".join(lines) + "\n")
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (1, 1)


# ------------------------------------------------ honest 139

def test_registry_names_honest():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert not J._dissent_error(
            {**WIN, "playbook": name}), name
        assert not S.secret_bearing({"playbook": name}), name
        assert not M._trade_dissent(
            {**WIN, "playbook": name}), name
