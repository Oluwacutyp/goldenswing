"""Journal/evidence truth lane audit (2026-12-13).

Defects pinned:
- recap/report stats fabricated win_rate 0.0 / avg_r 0.0 when
  every closed trade's R was unknown (daily recap already
  treats that as None — the markdown recap printed Win%: 0).
- TradeJournal had no hash chain: a tampered/deleted middle
  record was undetectable.
- broker/guard refusal detail (retcode, exact guard, numbers)
  lived only in process memory + reason text, never as a
  structured journal block.
"""
import json

from goldenswing.execution import reporting
from goldenswing.execution.learning import TradeJournal


def test_unknown_r_stats_are_none_not_zero():
    stats = reporting._stats(
        [{"r_net": None, "pnl_money": None} for _ in range(3)])
    # The same row object listed thrice is one aliased trade
    # (size5b dedupe), never triple-counted.
    row = {"r_net": None, "pnl_money": None}
    assert reporting._stats([row] * 3)["trades"] == 1
    assert stats["trades"] == 3
    assert stats["win_rate"] is None
    assert stats["avg_r"] is None
    assert stats["pf"] is None
    assert stats["r_unknown"] == 3
    agg = reporting._Agg()
    agg.add({"r_net": float("nan"), "pnl_money": float("inf")})
    assert agg.stats()["win_rate"] is None
    assert agg.stats()["avg_r"] is None


def test_recap_markdown_unknown_r_renders_na():
    md = reporting.render_recap_markdown(
        [{"playbook": "x", "r_net": None, "pnl_money": None,
          "direction": 1, "closed_ts": "2026-12-13T00:00:00Z",
          "reason": "?"}],
        title="daily", window_label="w")
    assert "Win%: n/a" in md
    assert "Win%: 0" not in md
    assert "R unknown" in md


def test_journal_hash_chain_detects_tamper(tmp_path):
    path = tmp_path / "j.jsonl"
    journal = TradeJournal(path)
    journal.append({"type": "open", "alert_id": "a"})
    journal.append({"type": "close", "alert_id": "a",
                    "r_net": 1.0})
    journal.append({"type": "note", "text": "x"})
    ok, bad = journal.verify_chain()
    assert ok and bad == 0
    lines = path.read_text().splitlines()
    rec = json.loads(lines[1])
    rec["r_net"] = 99.0
    lines[1] = json.dumps(rec)
    path.write_text("\n".join(lines) + "\n")
    ok, bad = TradeJournal(path).verify_chain()
    assert not ok and bad >= 1


def test_journal_chain_legacy_anchor_and_continue(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text(json.dumps(
        {"type": "note", "text": "legacy"}) + "\n")
    journal = TradeJournal(path)
    journal.append({"type": "note", "text": "new"})
    journal.append({"type": "note", "text": "newer"})
    ok, bad = journal.verify_chain()
    assert ok and bad == 0
    # A second instance continues the same chain, never forks.
    TradeJournal(path).append({"type": "note", "text": "third"})
    ok, bad = TradeJournal(path).verify_chain()
    assert ok and bad == 0


def test_refusal_block_structured_on_eval_record(tmp_path):
    from goldenswing.execution.mt5_runner import MT5Runner
    runner = MT5Runner.__new__(MT5Runner)
    runner._blocked_last_detail = {
        "playbook": "qm_m5", "leg": "margin",
        "reason": "margin: free 12.30 < required 40.00"}
    runner._last_broker_refusal = {
        "code": "order.unknown_broker", "retcode": -2,
        "message": 'Invalid "comment" argument',
        "bid": 3733.1, "ask": 3733.4,
        "order_type": "SELL", "candidate_age_s": 3.0,
        "valid_at_execution": True, "validity_reason": ""}
    block = runner._refusal_block("gate.solvency", "qm_m5")
    assert block["guard_leg"] == "margin"
    assert "free 12.30" in block["guard_reason"]
    block = runner._refusal_block("order.unknown_broker", "qm_m5")
    assert block["retcode"] == -2
    assert "comment" in block["message"]
    assert block["bid"] == 3733.1
    # Consumed once: a later unrelated eval never re-attaches
    # the stale refusal.
    assert runner._refusal_block(
        "order.unknown_broker", "qm_m5") is None
