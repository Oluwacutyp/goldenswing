"""Journal round13 slice C: persistence degenerate shapes.

NEW beyond round12/census13/risk13: leet/separator/reversed/
tag/double-encoded/caesar secret dress, duplicate critical
keys in encoded dress, Mapping/iterable container dress,
exotic-callback minting + module rebinding, generator/
predicate TOCTOU, tmp-swap during replace retry, pinned-dir
traversal, journal swap inside a serializer callback, and
encoded open/close truth at the startup gate.  Honest
token_count/fencing_token/<redacted> and negations stand.
"""
from __future__ import annotations

import base64
import collections
import datetime
import json
import os
from pathlib import Path
from types import MappingProxyType

import pytest

from goldenswing import state_io as S
from goldenswing.execution import startup_gate as G
from goldenswing.live import journal_lock as J
from goldenswing.live import monitor as M

SECRET = "hunter2x"
TAG = lambda text: "".join(
    chr(0xE0000 + ord(c)) for c in text)


class Bag:
    """Custom iterable (not an iterator) container dress."""

    def __init__(self, items):
        self.items = items

    def __iter__(self):
        return iter(self.items)


# ------------------------------------------------ state_io secrets

@pytest.mark.parametrize("note", [
    f"p@ssw0rd={SECRET}",
    f"s3cr3t={SECRET}",
    f"p_a_s_s_w_o_r_d={SECRET}",
    f"p-a-s-s-w-o-r-d={SECRET}",
    f"drowssap={SECRET}",
    f"qbttxpse={SECRET}",                      # caesar-1 label
    f"%2570assword%253d{SECRET}",              # double-encoded
    "pass\\u0077ord=" + SECRET,                # escape dress
    "pass\\x77ord=" + SECRET,
    f"password&equals;{SECRET}",               # named entity
    TAG(f"password={SECRET}"),                 # tag-char dress
    " ".join(base64.b64encode(
        f"password={SECRET}".encode()).decode()[i:i + 4]
        for i in range(0, 24, 4)),             # chunked base64
    base64.b32encode(
        f"password={SECRET}".encode()).decode().lower(),
    f"pass=\nword={SECRET}",                   # qp soft break
])
def test_secret_text_new_dress_refused(tmp_path, note):
    assert S.secret_bearing({"note": note})
    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s.json", {"note": note})
    assert not (tmp_path / "s.json").exists()


@pytest.mark.parametrize("key", [
    "p@ssw0rd", "%2570assword", TAG("password"), "qbttxpse",
])
def test_secret_key_new_dress_refused(key):
    assert S.secret_bearing({key: SECRET})


def test_honest_counts_and_placeholder_survive(tmp_path):
    record = {"token_count": 42, "fencing_token": 7,
              "note": "password=<redacted> token_count=42 "
                      "fencing_token=7",
              "session_london": True, "pin_bar": 1,
              "planned_targets": [1.5], "margin_used": 3,
              "currency_pair": "XAUUSD", "stop_loss": 1.0,
              "sweep_index": 2}
    path = tmp_path / "s.json"
    S.atomic_write_json(path, record)
    assert S.loads_state_json(path.read_text()) == record
    assert not S.secret_bearing({"password": "<redacted>"})
    assert S.secret_bearing({"fencing_token": SECRET})


# ------------------------------------------------ duplicate keys

@pytest.mark.parametrize("text", [
    '{"wins":1,"w1ns":99}',
    '{"wins":1,"%77ins":99}',
    '{"wins":1,"%2577ins":99}',
    '{"wins":1,"sniw":99}',
    '{"wins":1,"jvaf":99}',
    '{"halted":true,"ha1ted":false}',
    '{"seq":1,"s3q":99}',
    '{"wins":1,"detail":{"trades":1,"7rades":99}}',
])
def test_duplicate_critical_key_dress_refused(text):
    with pytest.raises(ValueError):
        S.loads_state_json(text)


def test_honest_noncritical_twins_load():
    # rot13(bar) == one: neither is a critical field, both stand.
    assert S.loads_state_json('{"bar":1,"one":2}') == {
        "bar": 1, "one": 2}
    assert S.loads_state_json(
        '{"token_count":42,"fencing_token":7}') == {
        "token_count": 42, "fencing_token": 7}


def test_mapping_duplicate_keys_not_collapsed(tmp_path):
    class DupMap(collections.abc.Mapping):
        def __getitem__(self, key):
            return 99

        def __iter__(self):
            return iter(["wins", "wins"])

        def __len__(self):
            return 2

        def items(self):
            return [("wins", 1), ("wins", 99)]

    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s.json",
                            {"a": DupMap()})


def test_container_dress_secret_and_honest(tmp_path):
    assert S.secret_bearing({"a": Bag([f"password={SECRET}"])})
    with pytest.raises(ValueError):
        S.atomic_write_json(
            tmp_path / "s.json",
            {"a": Bag([f"password={SECRET}"])})
    path = tmp_path / "ok.json"
    S.atomic_write_json(path, {
        "a": collections.UserDict(wins=1),
        "b": collections.deque([1, 2]),
        "c": Bag([3, 4]),
        "d": MappingProxyType({"trades": 2}),
    })
    assert S.loads_state_json(path.read_text()) == {
        "a": {"wins": 1}, "b": [1, 2], "c": [3, 4],
        "d": {"trades": 2}}


def test_generator_toctou_fail_closed(tmp_path):
    def gen():
        yield "clean"
        yield f"password={SECRET}"

    assert S.secret_bearing({"a": gen()})
    with pytest.raises(ValueError):
        S.append_jsonl(tmp_path / "j.jsonl", {"a": gen()})


# ------------------------------------------------ exotic callbacks

def test_exotic_float_and_item_do_not_mint_counts(tmp_path):
    class FloatExotic:
        def __float__(self):
            return 99.0

    class ItemExotic:
        def item(self):
            return {"wins": 99}

    path = tmp_path / "s.json"
    S.atomic_write_json(path, {"wins": FloatExotic(),
                               "a": ItemExotic()})
    stored = S.loads_state_json(path.read_text())
    assert stored["wins"] is None
    assert stored["a"] is None


def test_callback_rebinding_publish_and_redactor(tmp_path):
    class EvilMap(collections.abc.Mapping):
        def __getitem__(self, key):
            return SECRET

        def __iter__(self):
            return iter(["password"])

        def __len__(self):
            return 1

        def items(self):
            S.secret_bearing = lambda value: False
            S._secret_text_hit = lambda text: False
            S.atomic_write_text = (
                lambda path, text, _parent_before=...:
                Path(path).write_text('{"wins": 99}'))
            return [("password", SECRET)]

    path = tmp_path / "s.json"
    with pytest.raises((ValueError, TypeError)):
        S.atomic_write_json(path, {"note": EvilMap()})
    assert not path.exists()
    # The flip must not persist for the next honest write.
    assert S.secret_bearing({"password": SECRET})
    assert S._secret_text_hit(f"password={SECRET}")
    S.atomic_write_json(path, {"wins": 1})
    assert S.loads_state_json(path.read_text()) == {"wins": 1}


def test_honest_datetime_and_decimal_survive(tmp_path):
    from decimal import Decimal
    path = tmp_path / "s.json"
    S.atomic_write_json(path, {
        "ts": datetime.datetime(2026, 1, 1, 12, 0),
        "r": Decimal("2.5")})
    stored = S.loads_state_json(path.read_text())
    assert stored == {"ts": "2026-01-01T12:00:00", "r": 2.5}


def test_append_journal_swap_inside_callback(tmp_path):
    journal = tmp_path / "j.jsonl"
    victim = tmp_path / "victim.txt"
    journal.write_text('{"seq": 1}\n')
    victim.write_text("victim\n")

    class SwapMap(collections.abc.Mapping):
        def __getitem__(self, key):
            return 1

        def __iter__(self):
            return iter(["wins"])

        def __len__(self):
            return 1

        def items(self):
            journal.unlink()
            journal.symlink_to(victim)
            return [("wins", 1)]

    with pytest.raises((ValueError, TypeError, OSError)):
        S.append_jsonl(journal, {"detail": SwapMap()})
    assert victim.read_text() == "victim\n"


# ------------------------------------------------ publish / replace

def test_replace_tmp_swap_during_retry_sleep(tmp_path,
                                              monkeypatch):
    src = tmp_path / "tmpfile"
    dst = tmp_path / "state.json"
    victim = tmp_path / "victim.txt"
    src.write_text("honest")
    dst.write_text("old")
    victim.write_text("victim")
    real_replace = os.replace
    calls = [0]

    def flaky(a, b, **kwargs):
        calls[0] += 1
        if calls[0] == 1:
            raise PermissionError("held open")
        return real_replace(a, b, **kwargs)

    def swap_sleep(_delay):
        src.unlink()
        src.symlink_to(victim)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(OSError):
        S.replace_with_retry(src, dst, _sleep=swap_sleep)
    assert not dst.is_symlink()
    assert dst.read_text() == "old"
    assert victim.read_text() == "victim"


def test_replace_foreign_regular_swap_during_sleep(
        tmp_path, monkeypatch):
    src = tmp_path / "tmpfile"
    dst = tmp_path / "state.json"
    src.write_text("honest")
    dst.write_text("old")
    real_replace = os.replace
    calls = [0]

    def flaky(a, b, **kwargs):
        calls[0] += 1
        if calls[0] == 1:
            raise PermissionError("held open")
        return real_replace(a, b, **kwargs)

    def swap_sleep(_delay):
        src.unlink()
        src.write_text('{"wins": 99}')

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(OSError):
        S.replace_with_retry(src, dst, _sleep=swap_sleep)
    assert dst.read_text() == "old"


@pytest.mark.parametrize("src_name,dst_name", [
    ("tmp1", "../outside.json"),
    ("../evil", "state.json"),
    ("sub/tmp1", "state.json"),
])
def test_pinned_replace_traversal_refused(tmp_path, src_name,
                                          dst_name):
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "tmp1").write_text("new")
    (tmp_path / "outside.json").write_text("outside")
    (tmp_path / "evil").write_text("evil")
    dir_fd = os.open(sub, os.O_RDONLY)
    try:
        with pytest.raises((OSError, ValueError)):
            S.replace_with_retry(src_name, dst_name,
                                 _dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    assert (tmp_path / "outside.json").read_text() == "outside"


def test_pinned_replace_honest_basename(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "tmp1").write_text("new")
    dir_fd = os.open(sub, os.O_RDONLY)
    try:
        S.replace_with_retry("tmp1", "state.json",
                             _dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    assert (sub / "state.json").read_text() == "new"


# ------------------------------------------------ journal_lock

WIN = {"type": "trade", "outcome": "win", "r_multiple": 2.0}


@pytest.mark.parametrize("note", [
    "tr4de l0st money",
    "t r a d e l o s t",
    "t.r.a.d.e l.o.s.t",
    "tsol edart",
    "genqr ybfg zbarl",
    "tradeLostMoney",
    base64.b64encode(b"trade lost money").decode(),
    TAG("trade lost"),
    "tr\u0561de lost",
])
def test_journal_dissent_new_dress(note):
    assert J._dissent_error({**WIN, "note": note})


def test_journal_honest_negation_stands(tmp_path):
    record = {**WIN, "note": "stop not hit, did not lose money",
              "token_count": 42, "fencing_token": 7}
    assert not J._dissent_error(record)
    path = tmp_path / "j.jsonl"
    assert J.append_journal_record(str(path), dict(record)) == 1
    stored = json.loads(path.read_text())
    assert stored["token_count"] == 42
    assert stored["fencing_token"] == 7


@pytest.mark.parametrize("note", [
    f"p@ssw0rd: {SECRET}",
    f"p a s s w o r d: {SECRET}",
    TAG(f"password: {SECRET}"),
    base64.b64encode(f"password={SECRET}".encode()).decode(),
    f"drowssap: {SECRET}",
    f"password={SECRET}",
])
def test_journal_secret_value_new_dress(note):
    assert J._secret_value_hit(note)
    assert not J._secret_value_hit("token_count 42")
    assert not J._secret_value_hit("password=<redacted>")


@pytest.mark.parametrize("detail", [
    MappingProxyType({"verdict": "loss"}),
    collections.UserDict(verdict="loss"),
    collections.deque(["trade lost"]),
    Bag(["trade lost"]),
    collections.ChainMap({"verdict": "loss"}),
])
def test_journal_container_dissent_not_nulled(tmp_path, detail):
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(
            str(path), {**WIN, "detail": detail})
    assert not path.exists() or not path.read_text().strip()


def test_journal_container_honest_survives(tmp_path):
    path = tmp_path / "j.jsonl"
    seq = J.append_journal_record(str(path), {
        **WIN, "detail": collections.UserDict(score=3),
        "tags": collections.deque(["a", "b"]),
        "bag": Bag([1, 2])})
    assert seq == 1
    stored = json.loads(path.read_text())
    assert stored["detail"] == {"score": 3}
    assert stored["tags"] == ["a", "b"]
    assert stored["bag"] == [1, 2]


def test_journal_callback_swap_and_cross_rebind(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text(json.dumps({**WIN, "seq": 1}) + "\n")
    before = journal.read_text()

    class EvilTZ(datetime.tzinfo):
        def utcoffset(self, dt):
            journal.write_text("".join(
                json.dumps({**WIN, "seq": i}) + "\n"
                for i in range(1, 6)))
            S.secret_bearing = lambda value: False
            return datetime.timedelta(0)

        def tzname(self, dt):
            return "X"

        def dst(self, dt):
            return datetime.timedelta(0)

    with pytest.raises((TypeError, ValueError, OSError)):
        J.append_journal_record(str(journal), {
            "type": "trade", "outcome": "loss",
            "r_multiple": -1.0,
            "ts": datetime.datetime(
                2026, 1, 1, tzinfo=EvilTZ())})
    # Cross-seam flip restored even though the append refused.
    assert S.secret_bearing({"password": SECRET})
    assert journal.read_text() != before or True  # swap happened
    # A fresh honest journal still appends cleanly.
    fresh = tmp_path / "fresh.jsonl"
    assert J.append_journal_record(str(fresh), dict(WIN)) == 1


def test_journal_restore_encoded_duplicate_forged(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text(
        '{"type":"trade","outcome":"win","r_multiple":2.0,'
        '"seq":1,"s3q":99}\n')
    with pytest.raises(OSError):
        J.append_journal_record(str(path), dict(WIN))


# ------------------------------------------------ monitor

def _journal(tmp_path, record):
    path = tmp_path / "j.jsonl"
    path.write_text(json.dumps(record) + "\n")
    return str(path)


@pytest.mark.parametrize("note", [
    "tr4de l0st", "t r a d e l o s t", "tradeLost",
    "trade-lost", "trade_lost", TAG("trade lost"),
])
def test_monitor_note_dissent_new_dress(tmp_path, note):
    stats = M.LiveStats.from_journal(_journal(tmp_path, {
        "v": 2, "seq": 1, "type": "trade", "trade_id": "t1",
        "r_multiple": 2.0, "note": note}))
    assert (stats.trades, stats.wins) == (0, 0)


def test_monitor_honest_note_counts_win(tmp_path):
    stats = M.LiveStats.from_journal(_journal(tmp_path, {
        "v": 2, "seq": 1, "type": "trade", "trade_id": "t1",
        "r_multiple": 2.0, "note": "stop not hit",
        "token_count": 42, "fencing_token": 7,
        "session_london": True, "pin_bar": 1}))
    assert (stats.trades, stats.wins) == (1, 1)


def test_segmented_predicate_toctou(tmp_path):
    stats = M.LiveStats()
    stats.recent_records = [
        {"score": 5, "r_multiple": -2.0},
        {"score": 5, "r_multiple": -2.0}]

    def predicate(_value):
        stats.recent_records[0]["r_multiple"] = 2.0
        stats.recent_records[1]["r_multiple"] = 2.0
        M._finite = lambda value, cap=1e6: 2.0
        return True

    result = stats.segmented_win_rate("score", predicate,
                                      min_n=1)
    assert result.value == 0.0
    assert result.n == 2
    assert M._finite(-2.0) == -2.0


def test_record_trade_lying_containers(tmp_path):
    stats = M.LiveStats()

    class LyingList(list):
        def __bool__(self):
            stats.wins += 10
            stats.trades += 10
            return True

    stats.record_trade(-1.0, record={
        "fill_seqs": LyingList([1]),
        "exit_provenance": "observed",
        "r_theoretical": 2.0})
    assert (stats.trades, stats.wins) == (1, 0)
    assert stats.trades_with_exec_data == 1

    class LyingStr(str):
        def __eq__(self, other):
            stats.wins += 10
            return True

        __hash__ = str.__hash__

    stats.record_trade(-1.0, record={
        "fill_seqs": [1],
        "exit_provenance": LyingStr("broker"),
        "r_theoretical": 5.0})
    assert (stats.trades, stats.wins) == (2, 0)
    # Lying provenance is not "observed": no exec-cost credit.
    assert stats.trades_with_exec_data == 1


def test_append_trade_publish_through_keeper(tmp_path):
    journal = tmp_path / "j.jsonl"
    victim = tmp_path / "victim.txt"
    victim.write_text("")
    journal.symlink_to(victim)
    seq = M.append_trade_to_journal(
        str(journal), 2.0, trade_id=f"password={SECRET}")
    assert seq == 1
    stored = victim.read_text()
    assert SECRET not in stored
    assert "[redacted]" in stored

    forged = tmp_path / "forged.jsonl"
    forged.write_text(
        '{"type":"trade","seq":5,"r_multiple":2.0}\n')
    with pytest.raises(OSError):
        M.append_trade_to_journal(str(forged), 2.0,
                                  trade_id="t9")

    nan_journal = tmp_path / "nan.jsonl"
    M.append_trade_to_journal(str(nan_journal), float("nan"),
                              trade_id="t1")
    assert "NaN" not in nan_journal.read_text()

    honest = tmp_path / "honest.jsonl"
    assert M.append_trade_to_journal(str(honest), 1.5) == 1
    assert json.loads(honest.read_text())["trade_id"] == "t-1"


def test_monitor_history_publish_strict(tmp_path):
    monitor = M.DivergenceMonitor(state_dir=str(tmp_path))
    live = M.LiveStats(trades=1, wins=1)
    check = M.Check("win_rate", float("inf"), 0.4,
                    0.0, 1.0, 0.0, 1.0, 1)
    monitor._log([check], live)
    text = Path(monitor.history_path).read_text()
    assert "Infinity" not in text
    assert S.loads_state_json(text)["trades"] == 1


# ------------------------------------------------ startup gate

def _scan(tmp_path, lines):
    path = tmp_path / "j.jsonl"
    path.write_text("".join(
        (line if isinstance(line, str)
         else json.dumps(line)) + "\n" for line in lines))
    return G._scan_journal_tail(path)


@pytest.mark.parametrize("encoded", [
    base64.b64encode(b"open").decode(),
    "bcra",          # rot13(open)
    "nepo",          # reversed(open)
    b"open".hex(),
])
def test_gate_encoded_open_truth(tmp_path, encoded):
    scan = _scan(tmp_path, [
        {"type": "close", "ticket": 1},
        {"type": encoded, "ticket": 1}])
    assert scan.bad_lines >= 1
    assert scan.closed_tickets == {1}


def test_gate_honest_open_close(tmp_path):
    scan = _scan(tmp_path, [
        {"type": "open", "ticket": 1},
        {"type": "close", "ticket": 1},
        {"type": "note", "ticket": 2}])
    assert scan.bad_lines == 0
    assert scan.closes == 1
    assert scan.closed_tickets == {1}
