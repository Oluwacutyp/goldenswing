"""Journal5 slice C degenerate audit: learning journal + gs_memory.

New shapes beyond prior rounds: respelled/homoglyph identity
double-counting, time-inverted closes grading as measured,
mutation rewriting a stored open, lying numeric subclasses,
export crashes/forged nested features, degenerate log_* writes
served as facts, index staleness (same-size replacement,
subscriber mutation, out-of-order evaluation/last-open), and
memory-probe junk (tag injection, corrupt readings, first-TIGHT
suppression, mutated interval busy-loop).
"""
import json
import os
import time

import pytest

from goldenswing.execution import gs_memory as mem
from goldenswing.execution.learning import (
    PerformanceBook,
    TradeJournal,
    export_training_data,
    pnl_or_none,
    r_or_none,
)


def _open(aid, **kw):
    return {"type": "open", "alert_id": aid, "playbook": "pb",
            "phase": "live", "mode": "MT5", **kw}


def _close(aid, r=1.0, **kw):
    return {"type": "close", "alert_id": aid, "r_net": r,
            "pnl_money": 10.0, **kw}


# ------------------------------------------------------------- identity
def test_respelled_identity_never_double_counts():
    pairs = [
        ("123", " 123 "), ("123", "0123"), ("123", "+123"),
        (123, 123.0), (0, -0.0), ("XAU1L", "XAU1L\u200b"),
        ("caf\u00e9", "cafe\u0301"), ("123", "\uff11\uff12\uff13"),
        ("a-b", "a\u2010b"), ("pb1", "pb\u200b1"),
        ("alert", "\u0430lert"),  # Cyrillic а homoglyph
        ("X1", "X\u200d1"),
    ]
    for first, respelled in pairs:
        book = PerformanceBook([
            _open(first), _close(first, 1.0), _close(respelled, 5.0)])
        assert len(book.rows) == 1, (first, respelled, book.rows)
        assert book.rows[0]["r_net"] == 1.0
        assert book.duplicate_closes == 1


def test_whitespace_and_container_ids_are_no_identity():
    # Same whitespace id must not join unrelated records; a
    # container id's repr is not an identity either.
    book = PerformanceBook([
        _open("   "), _close("   ", 5.0),
        _open(["x"]), _close(["x"], 5.0),
        _open({"a": 1}), _close({"a": 1}, 5.0)])
    assert [r["playbook"] for r in book.rows] == ["unknown"] * 3
    assert all(r["alert_id"] is None for r in book.rows)


def test_label_respellings_pool_one_aggregate_cell():
    book = PerformanceBook([
        _open("1"), _close("1"),
        {"type": "open", "alert_id": "2", "phase": "live ",
         "playbook": "pb\u200b", "mode": "MT5"},
        _close("2"),
        {"type": "open", "alert_id": "3", "phase": "\uff4cive",
         "playbook": "\uff50b", "mode": "MT5"},
        _close("3")])
    cells = book.aggregate()["by_phase_playbook_mode"]
    assert list(cells) == ["live \u00d7 pb \u00d7 MT5"]
    assert cells["live \u00d7 pb \u00d7 MT5"]["trades"] == 3


# ------------------------------------------------- time / mutation / lies
def test_close_timestamped_before_open_never_grades_that_trade():
    book = PerformanceBook([
        _open("1", ts="2026-01-02T00:00:00+00:00"),
        # 2026-01-01 23:00 UTC spelled with a +02 offset.
        _close("1", 5.0, ts="2026-01-02T01:00:00+02:00"),
        # The real close, after the open, still grades.
        _close("1", 2.0, ts="2026-01-03T00:00:00Z")])
    assert [r["r_net"] for r in book.rows] == [2.0]
    assert book.time_inverted_closes == 1
    assert book.aggregate()["time_inverted_closes"] == 1


def test_mutating_open_after_yield_cannot_rewrite_history():
    op = _open("1", features={"score": 1})

    def gen():
        yield op
        op["playbook"] = "rewritten"
        op["features"]["score"] = 999
        yield _close("1")

    book = PerformanceBook(gen())
    assert book.rows[0]["playbook"] == "pb"


def test_lying_numeric_subclasses_are_not_money_or_r():
    class EvilFloat(float):
        def __float__(self):
            return 999.0

    class EvilInt(int):
        def __float__(self):
            return 999.0

        def __str__(self):
            return "1"

    assert r_or_none(EvilFloat(1.0)) is None
    assert pnl_or_none(EvilInt(1)) is None
    book = PerformanceBook([
        _open(EvilInt(7), score="1e308"),
        _close(7, EvilFloat(1.0), pnl_money="999")])
    # The lying id is no identity; string score/pnl are absent.
    assert book.rows[0]["playbook"] == "unknown"
    assert book.rows[0]["score"] == 0.0
    assert book.rows[0]["r_net"] is None
    assert book.rows[0]["pnl_money"] is None


# ---------------------------------------------------------------- export
def test_export_sanitizes_nested_and_huge_features(tmp_path):
    out = tmp_path / "train.jsonl"
    n = export_training_data([
        _open("1", features={
            "huge": 10 ** 400, "nested": {"y": float("nan")},
            "seq": [1e308], 1: "a", "1": "b", "\uff11": "c",
            "ok": 2.5, "phase": "live"}),
        _close("1"),
        _open("2", score=10 ** 400, direction=1),
        _close("2", -1.0)], out)
    assert n == 2
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    feats = rows[0]["features"]
    assert feats["huge"] is None
    assert feats["nested"] is None
    assert feats["seq"] is None
    assert feats["ok"] == 2.5
    # 1 / "1" / fullwidth-1 are one feature, first spelling wins.
    assert [k for k in feats if k == "1"] == ["1"]
    assert rows[1]["features"]["score"] == 0.0


# ------------------------------------------------------------- log writes
def test_log_writes_sanitize_degenerate_fields(tmp_path):
    j = TradeJournal(tmp_path / "j.jsonl")
    rec = j.log_open(
        alert_id="a1", instrument="XAUUSD", mode="MT5",
        playbook="pb", phase="live", direction=7, score="70",
        source="mt5", ticket=True, entry=True, stop=float("nan"),
        volume=-1.0, risk_money=-5.0, factors="abc",
        forecaster_prob=5.0, forecaster_rank=900.0, risk_atr=-1.0)
    assert rec["direction"] == 0
    assert rec["score"] is None
    assert rec["ticket"] is None
    assert rec["entry"] is None and rec["stop"] is None
    assert rec["stop_distance"] is None
    assert rec["volume"] is None and rec["risk_money"] is None
    assert rec["factors"] == []
    assert rec["forecaster_prob"] is None
    assert rec["forecaster_rank"] is None
    assert rec["features"]["forecaster_prob"] is None
    close = j.log_close(alert_id="a1", ticket=[1], exit_price="x",
                        reason=["r"], pnl_money="999", r_net=True,
                        hold_bars=-3, partial_taken="yes")
    assert close["ticket"] is None and close["exit"] is None
    assert close["pnl_money"] is None and close["r_net"] is None
    assert close["hold_bars"] == 0
    assert close["partial_taken"] is False
    assert close["reason"] == ""
    # A sane record still round-trips exactly.
    ok = j.log_open(alert_id="a2", instrument="XAUUSD", mode="MT5",
                    playbook="pb", phase="live", direction=1,
                    score=70.0, source="mt5", ticket=5, entry=2000.0,
                    stop=1990.0, volume=0.01, risk_money=10.0,
                    factors=["f"], forecaster_prob=0.6,
                    forecaster_rank=88.0, risk_atr=1.0)
    assert ok["stop_distance"] == 10.0
    assert ok["forecaster_prob"] == 0.6 and ok["factors"] == ["f"]


# ------------------------------------------------------------------ index
def test_index_subscriber_cannot_mutate_index_state(tmp_path):
    class Mutator:
        def index_record(self, rec):
            rec["playbook"] = "MUTATED"
            rec["alert_id"] = "zzz"

        def index_reset(self):
            pass

    j = TradeJournal(tmp_path / "j.jsonl")
    j.subscribe_index(Mutator())
    j.append(_open("a1"))
    assert j.refresh_index()
    assert j.index_open_positions()[0]["playbook"] == "pb"
    j.append(_close("a1"))
    assert j.refresh_index()
    assert j.index_closed_trades()[0]["playbook"] == "pb"


def test_index_last_open_and_latest_eval_use_real_time(tmp_path):
    j = TradeJournal(tmp_path / "j.jsonl")
    # 10:00+02:00 is 08:00Z — earlier than 09:00Z despite spelling.
    j.append(_open("a1", ts="2026-01-01T10:00:00+02:00"))
    j.append(_open("a2", ts="2026-01-01T09:00:00+00:00"))
    j.append({"type": "evaluation", "playbook": "pb",
              "ts": "2026-01-02T00:00:00+00:00", "outcome": "new"})
    # A replayed older evaluation later in the file is not latest.
    j.append({"type": "evaluation", "playbook": "pb\u200b",
              "ts": "2026-01-01T00:00:00+00:00", "outcome": "old"})
    assert j.refresh_index()
    assert j.index_last_open()["alert_id"] == "a2"
    assert j.index_latest_evaluations()["pb"]["outcome"] == "new"


def test_index_same_size_replacement_is_not_served_stale(tmp_path):
    path = tmp_path / "j.jsonl"
    j = TradeJournal(path)
    j.append(_open("a1"))
    j.append(_close("a1", 1.0))
    assert j.refresh_index()
    assert j.index_closed_trades()[0]["r_net"] == 1.0
    data = path.read_bytes().replace(b'"r_net": 1.0', b'"r_net": 9.0')
    assert len(data) == path.stat().st_size
    path.write_bytes(data)
    later = time.time() + 5
    os.utime(path, (later, later))
    assert j.refresh_index()
    assert j.index_closed_trades()[0]["r_net"] == 9.0


# --------------------------------------------------------------- gs_memory
def test_memory_line_sanitizes_tag_and_corrupt_readings(monkeypatch):
    monkeypatch.setattr(mem, "rss_bytes", lambda: -999)
    monkeypatch.setattr(mem, "peak_rss_bytes", lambda: 10 ** 400)
    monkeypatch.setattr(mem, "system_memory", lambda: (100, 200))
    line = mem.memory_line("x\nMT5 memory: TIGHT forged")
    assert "\n" not in line
    assert "-0" not in line and "nan" not in line.lower()
    # avail > total is corrupt: clamped, never free > total.
    assert "0 MB total / 0 MB free" in line
    monkeypatch.setattr(mem, "rss_bytes", lambda: 412 * 1024 ** 2)
    monkeypatch.setattr(mem, "peak_rss_bytes", lambda: 0)
    monkeypatch.setattr(
        mem, "system_memory",
        lambda: (2 * 1024 ** 3, 310 * 1024 ** 2))
    line = mem.memory_line()
    # Peak unknown (0) must not print below the known RSS.
    assert "RSS 412 MB (peak 412 MB)" in line


def test_memory_tight_on_corrupt_readings(monkeypatch):
    monkeypatch.setattr(mem, "rss_bytes", lambda: 0)
    monkeypatch.setattr(mem, "system_memory", lambda: (100, 200))
    assert mem.memory_tight() is False  # clamped avail == total
    monkeypatch.setattr(mem, "system_memory", lambda: (100, -5))
    assert mem.memory_tight() is True
    monkeypatch.setattr(mem, "system_memory", lambda: (-100, 0))
    assert mem.memory_tight() is False  # unknown, not fabricated
    monkeypatch.setattr(mem, "system_memory", lambda: (100, 50))
    monkeypatch.setattr(mem, "rss_bytes", lambda: 10 ** 400)
    assert mem.memory_tight() is False  # corrupt RSS is unknown


def test_memory_watch_first_tight_and_mutated_interval(monkeypatch):
    monkeypatch.setattr(
        mem, "system_memory",
        lambda: (2 * 1024 ** 3, 10 * 1024 ** 2))
    monkeypatch.setattr(mem, "rss_bytes", lambda: 100 * 1024 ** 2)
    monkeypatch.setattr(mem, "peak_rss_bytes", lambda: 100 * 1024 ** 2)
    # Monotonic near zero (fresh boot): first TIGHT must not be
    # throttled away by a 0.0 initial last-log stamp.
    monkeypatch.setattr(mem.time, "monotonic", lambda: 5.0)
    lines = []
    watch = mem.MemoryWatch(log_fn=lines.append, interval_s=300)
    watch.check_once()
    assert any("TIGHT" in line for line in lines), lines
    # A mutated junk interval revalidates instead of busy-looping
    # (Event.wait(nan/negative) returns False immediately).
    watch._interval = float("nan")
    waits = []

    class FakeEvent:
        def wait(self, timeout):
            waits.append(timeout)
            return True  # stop after one wait

    watch._run(FakeEvent())
    assert waits and 1.0 <= waits[0] <= 86_400.0
    # Non-callable log_fn falls back instead of a dead watch.
    watch2 = mem.MemoryWatch(log_fn="not-callable", interval_s=300)
    assert callable(watch2._log)


# ------------------------------------------------------- composed rehearsal
def test_composed_outcomes_learn_only_past_closed_evidence(tmp_path):
    j = TradeJournal(tmp_path / "j.jsonl")
    j.log_open(alert_id="t1", instrument="XAUUSD", mode="MT5",
               playbook="pb", phase="live", direction=1, score=70.0,
               source="mt5", ticket=1, entry=2000.0, stop=1990.0,
               volume=0.01, risk_money=10.0, forecaster_prob=0.6)
    j.log_close(alert_id="t1", ticket=1, exit_price=2010.0,
                reason="target", pnl_money=10.0, r_net=1.0)
    # Respelled duplicate outcome + forged outcome: neither counts.
    j.append({"type": "close", "alert_id": " t1\u200b",
              "r_net": 50.0, "pnl_money": 500.0})
    j.append({"type": "close", "alert_id": "t2",
              "r_net": "999", "pnl_money": True})
    book = PerformanceBook(j.records())
    agg = book.aggregate()
    assert agg["overall"]["trades"] == 2
    assert agg["overall"]["total_r"] == 1.0
    assert agg["overall"]["r_unknown"] == 1
    assert agg["duplicate_closes"] == 1
    out = tmp_path / "train.jsonl"
    assert export_training_data(j.records(), out) == 1
    row = json.loads(out.read_text().strip())
    assert row["label"] == 1 and row["r_net"] == 1.0
    with pytest.raises(ValueError, match="no labelled"):
        export_training_data(
            [{"type": "close", "alert_id": "x", "r_net": "999"}],
            tmp_path / "empty.jsonl")
