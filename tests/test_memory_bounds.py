"""Journal memory bounds: index retention capped, aggregates
streaming, recent bounded (200k-record shape in miniature)."""
import json

from goldenswing.execution import reporting
from goldenswing.execution.learning import INDEX_CLOSED_CAP, TradeJournal


def _journal(tmp_path, n):
    path = tmp_path / "j.jsonl"
    with path.open("w") as fh:
        for i in range(n):
            fh.write(json.dumps(
                {"type": "open", "alert_id": f"a{i}",
                 "playbook": "qm_m15", "direction": 1,
                 "entry": 3700.0, "stop": 3690.0,
                 "ts": "2026-12-01T00:00:00+00:00"}) + "\n")
            fh.write(json.dumps(
                {"type": "close", "alert_id": f"a{i}",
                 "exit": 3710.0, "reason": "tp", "r_net": 1.0,
                 "pnl_money": 10.0,
                 "ts": "2026-12-12T00:00:00+00:00"}) + "\n")
    return TradeJournal(path)


def test_index_retention_bounded(tmp_path):
    j = _journal(tmp_path, INDEX_CLOSED_CAP + 500)
    j.refresh_index()
    assert len(j._index_closed) == INDEX_CLOSED_CAP
    assert len(j._index_opens) == 0
    assert j.index_closed_total() == INDEX_CLOSED_CAP + 500
    assert j.index_closed_truncated()


def test_stats_and_recent_stream_full_history(tmp_path):
    j = _journal(tmp_path, INDEX_CLOSED_CAP + 500)
    j.refresh_index()
    stats = reporting.paper_book_stats(j)
    assert stats["book"]["trades"] == INDEX_CLOSED_CAP + 500
    assert stats["book"]["total_r"] == INDEX_CLOSED_CAP + 500
    recent = reporting.recent_trades(j, 5)
    assert [t["alert_id"] for t in recent] == [
        f"a{INDEX_CLOSED_CAP + 495 + i}" for i in range(5)]
    bundle = reporting.report_bundle(j, "2026-12-12")
    assert bundle["book"]["trades"] == INDEX_CLOSED_CAP + 500
    assert len(bundle["recent"]) == 10
