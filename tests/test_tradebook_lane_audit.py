"""Tradebook lane: ONE open/close identity fold.

The reporting full scans once folded differently from the
journal index and PerformanceBook — a close-without-open was
dropped by the scan and graded by the index/book, a duplicate
open rewrote last-wins, no-id records joined each other, 123
and "123" split, and an unhashable alert_id crashed the scan.
So /report answered two ways depending on which path served
it, and the equivalence pin compared the index against itself
(reporting refreshes the index inside _use_index).

Every stream below must fold identically through the scan,
the index, PerformanceBook, and report_bundle's aggregates.
"""
import json

import pytest

from goldenswing.execution import reporting
from goldenswing.execution.learning import TradeJournal


class _ScanOnly:
    """No index reachable: forces the reporting full scan."""

    def __init__(self, journal):
        self._journal = journal
        self.path = journal.path

    def iter_records(self):
        yield from self._journal.iter_records()

    @property
    def last_read_bad_lines(self):
        return self._journal.last_read_bad_lines


def _open(aid, pb="qm"):
    return {"type": "open", "alert_id": aid, "playbook": pb,
            "direction": 1, "entry": 100.0, "stop": 99.0,
            "ts": "2026-11-10T10:00:00+00:00"}


def _close(aid, r=1.0):
    return {"type": "close", "alert_id": aid, "exit": 101.0,
            "r_net": r, "pnl_money": 10.0,
            "ts": "2026-11-10T11:00:00+00:00"}


STREAMS = {
    "ghost_close": [_close("ghost", 0.5)],
    "duplicate_open": [_open("a", "first"), _open("a", "second"),
                       _close("a")],
    "duplicate_open_still_open": [_open("a", "first"),
                                  _open("a", "second")],
    "id_type": [_open(123), _close("123")],
    "no_id": [_open(None), _close(None), _open(""), _close("")],
    "unhashable_id": [_open(["x"]), _close(["x"])],
    "duplicate_ghost_close": [_close("g", 0.5), _close("g", 0.9)],
    "id_reuse": [_open("a"), _close("a", 1.0),
                 _open("a", "new"), _close("a", 2.0)],
    "close_before_open": [_close("a", 1.0), _open("a")],
    "duplicate_close": [_open("a"), _close("a", 1.0),
                        _close("a", 9.0)],
}


@pytest.mark.parametrize("name", sorted(STREAMS))
def test_scan_index_book_bundle_agree(tmp_path, name):
    path = tmp_path / "j.jsonl"
    path.write_text("".join(json.dumps(r) + "\n"
                            for r in STREAMS[name]))
    journal = TradeJournal(path)
    scan = _ScanOnly(journal)

    scan_trades = reporting.iter_paper_trades(scan)
    scan_opens = reporting.open_positions(scan)
    scan_today, scan_scan_opens, bad = reporting.trade_book_scan(
        scan, "2026-11-10")
    bundle = reporting.report_bundle(scan, "2026-11-10")
    assert bad == 0

    assert journal.refresh_index()
    assert journal.index_ready
    assert reporting.iter_paper_trades(journal) == scan_trades
    assert reporting.open_positions(journal) == scan_opens
    idx_today, idx_opens, idx_bad = reporting.trade_book_scan(
        journal, "2026-11-10")
    assert (idx_today, idx_opens, idx_bad) == (
        scan_today, scan_scan_opens, bad)
    assert scan_scan_opens == scan_opens
    assert scan_today == scan_trades  # every close is "today"

    book = journal.performance()
    assert [(r["alert_id"], r["r_net"]) for r in book.rows] == [
        (t["alert_id"], t["r_net"]) for t in scan_trades]
    assert bundle["book"]["trades"] == len(scan_trades)
    assert bundle["book"].get("total_r", 0.0) == pytest.approx(
        sum(t["r_net"] for t in scan_trades))
    assert bundle["open_count"] == len(scan_opens)
    assert bundle["opens"] == scan_opens
    assert reporting.recent_trades(scan, 10) == scan_trades[-10:]
    assert reporting.recent_trades(journal, 10) == scan_trades[-10:]
