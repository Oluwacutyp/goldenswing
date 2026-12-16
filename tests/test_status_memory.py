"""GS /status MemoryError — the trade section must not load the journal.

Live defect (owner, 2026-12-04 ~19:05 MST): ``/status`` replied
``/status failed: MemoryError:`` on the 2GB trading box while the
engine already held ~976MB. Cause: ``_mt5_status`` loaded the whole
trade journal THREE times (positions, trades, opens), each load one
list of every record.

These tests pin the fix:
- /status makes ZERO full-journal ``records()`` loads (streaming only);
- the trade section's peak memory on a 200k-record journal stays
  bounded (tens of MB, not the journal times three);
- one streaming pass yields today's closed trades + open positions;
- a journal read that still fails names itself (what it was doing,
  how big the journal is) instead of a bare ``MemoryError:``;
- small-journal output is identical to before.
"""
from __future__ import annotations

import json
import tracemalloc
from datetime import datetime, timedelta, timezone

from goldenswing.alerts.commands import CommandContext
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.mt5_commands import mt5_router
from goldenswing.execution.reporting import (
    iter_paper_trades,
    open_positions,
)

OWNER = "12345"


def _update(text: str, chat_id: str = OWNER, update_id: int = 1) -> dict:
    return {"update_id": update_id,
            "message": {"message_id": 1,
                        # Real DM shape: the sender names himself
                        # (tg5b — a sender-less update no longer
                        # passes the legacy chat-only gate).
                        "from": {"id": chat_id, "is_bot": False},
                        "chat": {"id": chat_id, "type": "private"},
                        "text": text}}


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _yesterday() -> str:
    return (datetime.now(timezone.utc).date()
            - timedelta(days=1)).isoformat()


def _small_journal(tmp_path):
    """a1 closed today +1.5R, a2 closed yesterday -1R, a3 still open."""
    j = TradeJournal(tmp_path / "journal.jsonl")
    j.log_open(alert_id="a1", instrument="XAUUSD", mode="swing",
               playbook="fvg_midline", phase="m", direction=1, score=70,
               source="paper", ticket=1, entry=2600.0, stop=2590.0,
               volume=1.0, risk_money=100.0)
    j.log_close(alert_id="a1", ticket=1, exit_price=2615.0,
                reason="trail", pnl_money=150.0, r_net=1.5, hold_bars=5)
    y = _yesterday() + "T12:00:00+00:00"
    j.append({"type": "open", "ts": y, "alert_id": "a2",
              "instrument": "XAUUSD", "mode": "swing",
              "playbook": "trendline_retest", "phase": "m", "direction": -1,
              "score": 65, "source": "paper", "ticket": 2, "entry": 2620.0,
              "stop": 2630.0, "volume": 1.0, "risk_money": 100.0})
    j.append({"type": "close", "ts": y, "alert_id": "a2", "ticket": 2,
              "exit": 2630.0, "reason": "stop", "pnl_money": -100.0,
              "r_net": -1.0, "hold_bars": 3})
    j.log_open(alert_id="a3", instrument="XAUUSD", mode="swing",
               playbook="sweep_reversal", phase="m", direction=1, score=69,
               source="paper", ticket=3, entry=2610.0, stop=2600.0,
               volume=1.0, risk_money=100.0)
    return j


def _ctx(journal, tmp_path):
    return CommandContext(
        journal=journal, journal_path=journal.path, paper=None,
        feed_status={"ok": True, "reason": None},
        measured_oos=[], reports_dir=tmp_path)


def _write_big_journal(path):
    """200k records: 200 opens, 100 closes (50 today, 50 yesterday),
    the rest notes. Opens precede their closes (append-only order)."""
    today = _today()
    yesterday = _yesterday()
    with path.open("w", encoding="utf-8") as fh:
        for i in range(200):
            fh.write(json.dumps({
                "type": "open", "ts": f"2026-11-2{i % 9}T10:00:00+00:00",
                "alert_id": f"o{i:05d}", "instrument": "XAUUSD",
                "mode": "swing", "playbook": "fvg_midline", "phase": "m",
                "direction": 1 if i % 2 == 0 else -1, "score": 70,
                "source": "paper", "ticket": 1000 + i,
                "entry": 2600.0 + i, "stop": 2590.0 + i, "volume": 1.0,
                "risk_money": 100.0}) + "\n")
        for i in range(100):
            day = today if i < 50 else yesterday
            fh.write(json.dumps({
                "type": "close", "ts": f"{day}T15:00:00+00:00",
                "alert_id": f"o{i:05d}", "ticket": 1000 + i,
                "exit": 2615.0, "reason": "trail", "pnl_money": 150.0,
                "r_net": 1.5, "hold_bars": 5}) + "\n")
        for i in range(199_700):
            fh.write(json.dumps({
                "type": "note",
                "ts": f"2026-11-2{i % 9}T10:{i % 60:02d}:00+00:00",
                "text": f"mt5 note {i} — filler record standing in for "
                        f"signals, assessments and cycle notes"}) + "\n")


# ------------------------------------------------------------ the defect
def test_status_makes_no_full_journal_load(tmp_path, monkeypatch):
    """_mt5_status must stream, never records(): on base this is 3."""
    j = _small_journal(tmp_path)
    calls = {"n": 0}
    orig = TradeJournal.records

    def counting(self):
        calls["n"] += 1
        return orig(self)

    monkeypatch.setattr(TradeJournal, "records", counting)
    router = mt5_router(OWNER)
    result, _ = router.dispatch(_update("/status"), _ctx(j, tmp_path))
    assert calls["n"] == 0
    assert "Today (trading day)" in result.text
    assert "closed trades  1" in result.text


def test_trade_section_bounded_memory_on_big_journal(tmp_path):
    """The old usage shape (trades + opens for /status) on a 200k
    journal must stay in tens of MB — on base each call loads the
    whole journal into a list, so the peak is hundreds of MB."""
    path = tmp_path / "big.jsonl"
    _write_big_journal(path)
    j = TradeJournal(path)
    tracemalloc.start()
    try:
        trades = iter_paper_trades(j)
        opens = open_positions(j)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(trades) == 100
    assert len(opens) == 100
    assert peak < 40 * 1024 * 1024, f"peak {peak / 1024 / 1024:.1f} MB"


def test_trade_book_scan_single_pass(tmp_path):
    """One streaming pass yields today's closes + open positions."""
    from goldenswing.execution.reporting import trade_book_scan

    path = tmp_path / "big.jsonl"
    _write_big_journal(path)
    j = TradeJournal(path)
    todays, opens, bad = trade_book_scan(j, _today())
    assert len(todays) == 50
    assert len(opens) == 100
    assert bad == 0
    assert all((t["closed_ts"] or "")[:10] == _today() for t in todays)
    assert todays[0]["playbook"] == "fvg_midline"
    assert todays[0]["r_net"] == 1.5


# ------------------------------------------------------------ failure naming
class _FailingJournal:
    """A journal whose every read raises MemoryError, with a real
    file behind it so the failure can name the journal's size."""

    def __init__(self, path):
        self.path = path

    def records(self):
        raise MemoryError()

    def records_with_health(self):
        raise MemoryError()

    def iter_records(self):
        raise MemoryError()
        yield  # makes this a generator, so the raise fires on iteration


def test_status_names_journal_memory_failure(tmp_path):
    """A journal read that still fails must name what it was doing
    and how big the journal is — never a bare ``MemoryError:``."""
    path = tmp_path / "journal.jsonl"
    path.write_bytes(b"x" * 2048)  # 2.0 KB, stat-able
    fake = _FailingJournal(path)
    c = CommandContext(
        journal=fake, journal_path=path, paper=None,
        feed_status={"ok": True, "reason": None},
        measured_oos=[], reports_dir=tmp_path)
    router = mt5_router(OWNER)
    result, _ = router.dispatch(_update("/status"), c)
    t = result.text
    assert "MT5 ENGINE STATUS" in t  # the status itself still answers
    assert "out of memory" in t
    assert "today's trades" in t
    assert "2.0 KB" in t
    assert "/status failed: MemoryError:" not in t


def test_status_names_failure_with_live_positions(tmp_path):
    """With live terminal positions the note lands in the Today
    section instead (positions come from the terminal, no journal
    needed) — and appears exactly once."""
    path = tmp_path / "journal.jsonl"
    path.write_bytes(b"x" * 2048)  # 2.0 KB, stat-able
    fake = _FailingJournal(path)
    c = CommandContext(
        journal=fake, journal_path=path, paper=None,
        feed_status={"ok": True, "reason": None},
        live_positions=[{"ticket": 7, "playbook": "fvg_midline",
                         "direction": 1, "entry_price": 2600.0,
                         "sl": 2590.0}],
        measured_oos=[], reports_dir=tmp_path)
    router = mt5_router(OWNER)
    result, _ = router.dispatch(_update("/status"), c)
    t = result.text
    assert "#7 fvg_midline LONG" in t  # live position still shows
    assert t.count("out of memory") == 1  # the note, exactly once
    assert "today (trading day): unknown — trade journal unreadable" in t


# ------------------------------------------------------------ output identity
def test_status_trade_section_small_journal(tmp_path):
    """Small-journal trade section is byte-identical to the old shape:
    today counts, last signal, open position line."""
    j = _small_journal(tmp_path)
    router = mt5_router(OWNER)
    result, _ = router.dispatch(_update("/status"), _ctx(j, tmp_path))
    t = result.text
    assert "closed trades  1" in t
    assert "day result     🟢 +1.50R (🟢 +150.00)" in t
    assert "last signal    sweep_reversal" in t
    assert "#3 sweep_reversal LONG" in t


# ------------------------------------------------------------ records() preserved
def test_records_behavior_preserved(tmp_path):
    """records()/records_with_health() keep their contract (torn line
    counted, never fatal); iter_records streams the same records."""
    j = _small_journal(tmp_path)
    with j.path.open("a", encoding="utf-8") as fh:
        fh.write('{"type": "open", "alert_id": "bad"\n')
    recs, bad = j.records_with_health()
    assert bad == 1
    assert len(recs) == 5
    assert [r["type"] for r in j.iter_records()] == [
        "open", "close", "open", "close", "open"]
    assert j.last_read_bad_lines == 1
    assert len(j.records()) == 5
