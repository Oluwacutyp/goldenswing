"""Learning/calibration honesty: unknown R is unknown, never a
fabricated 0R loss, pf=inf, or a losing training label."""
import json
import math

from goldenswing.execution import judgment_calibration as jc
from goldenswing.execution import learning as ln


def _book(r_values):
    records = []
    for i, r in enumerate(r_values):
        records.append({"type": "open", "alert_id": f"a{i}",
                        "playbook": "p", "phase": "x", "mode": "paper"})
        records.append({"type": "close", "alert_id": f"a{i}",
                        "r_net": r, "pnl_money": None})
    return ln.PerformanceBook(records)


def test_unknown_r_not_coerced_to_zero():
    book = _book([math.nan, math.inf, None, "1.5", True])
    assert [row["r_net"] for row in book.rows] == [None] * 5


def test_stats_unknown_r_undefined_not_fabricated():
    stats = _book([math.nan, None]).aggregate()["overall"]
    assert stats["trades"] == 2
    assert stats["win_rate"] is None
    assert stats["avg_r"] is None
    assert stats["pf"] is None
    assert stats["r_unknown"] == 2


def test_stats_mixed_known_unknown():
    stats = _book([2.0, -1.0, math.nan]).aggregate()["overall"]
    assert stats["win_rate"] == 50.0
    assert stats["avg_r"] == 0.5
    assert stats["pf"] == 2.0
    assert stats["r_unknown"] == 1


def test_stats_all_wins_pf_unbounded():
    stats = _book([1.0, 2.0]).aggregate()["overall"]
    assert stats["pf"] == float("inf")
    assert stats["win_rate"] == 100.0


def test_export_skips_unknown_outcome(tmp_path):
    records = [
        {"type": "open", "alert_id": "bad",
         "features": {"score": 50}},
        {"type": "close", "alert_id": "bad", "r_net": math.nan},
        {"type": "open", "alert_id": "good",
         "features": {"score": 60}},
        {"type": "close", "alert_id": "good", "r_net": 1.5,
         "pnl_money": 10.0},
    ]
    out = tmp_path / "train.jsonl"
    assert ln.export_training_data(records, out) == 1
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert rows[0]["alert_id"] == "good"
    assert rows[0]["label"] == 1


def test_classify_outcome_exact_numeric_only():
    assert jc.classify_outcome("1.5") is None
    assert jc.classify_outcome(True) is None
    assert jc.classify_outcome(math.nan) is None
    assert jc.classify_outcome(1.5) == "continuation"
