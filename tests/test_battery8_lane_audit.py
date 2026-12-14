"""Battery8 lane audit: harvest profit-factor format + journal
write-failure counting on a non-directory parent."""
import zipfile
from pathlib import Path

import pytest

from goldenswing.alerts.commands import CommandContext, build_harvest_bundle
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.reporting import load_measured_oos


def test_harvest_results_md_profit_factor_line(tmp_path):
    journal = TradeJournal(tmp_path / "journal.jsonl")
    journal.log_open(
        alert_id="a1", instrument="XAUUSD", mode="swing",
        playbook="fvg_midline", phase="m", direction=1, score=70,
        source="paper", ticket=1, entry=2600.0, stop=2590.0,
        volume=1.0, risk_money=100.0)
    journal.log_close(
        alert_id="a1", ticket=1, exit_price=2615.0, reason="trail",
        pnl_money=150.0, r_net=1.5, hold_bars=5)
    journal.log_open(
        alert_id="a2", instrument="XAUUSD", mode="swing",
        playbook="trendline_retest", phase="m", direction=-1,
        score=65, source="paper", ticket=2, entry=2620.0,
        stop=2630.0, volume=1.0, risk_money=100.0)
    journal.log_close(
        alert_id="a2", ticket=2, exit_price=2630.0, reason="stop",
        pnl_money=-100.0, r_net=-1.0, hold_bars=3)
    ctx = CommandContext(
        journal=journal, journal_path=journal.path,
        measured_oos=load_measured_oos(),
        reports_dir=tmp_path / "reports")
    zip_path, _manifest = build_harvest_bundle(ctx)
    with zipfile.ZipFile(zip_path) as zf:
        results = zf.read("RESULTS.md").decode("utf-8")
    assert "profit_factor: 1.50" in results


def test_journal_blocker_parent_failure_counted_and_named(tmp_path):
    journal = TradeJournal(tmp_path / "j.jsonl")
    blocker = tmp_path / "nope"
    blocker.write_text("not a directory")
    journal.path = blocker / "j.jsonl"
    with pytest.raises(OSError):
        journal.append({"type": "note", "text": "x"})
    assert journal.write_failures == 1
    assert journal.last_write_error
    assert Path(journal.path).parent == blocker
