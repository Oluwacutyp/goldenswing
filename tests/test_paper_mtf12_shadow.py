"""Paper-shadow runner: journals to a SEPARATE file, never the live journal."""
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.paper_mtf12_shadow import run_shadow


def _bars(tmp_path):
    # Rising then falling H1 bars so the engine has structure to read.
    # 400 bars is enough for the 30-bar warmup + swings.
    idx = pd.date_range("2026-01-01", periods=400, freq="h", tz="UTC")
    import math
    close = [4000.0 + 30.0 * math.sin(i / 25.0) + i * 0.05 for i in range(400)]
    df = pd.DataFrame({
        "ts": idx,
        "open": close, "high": [c + 2.0 for c in close],
        "low": [c - 2.0 for c in close], "close": close,
        "volume": [100] * 400,
    })
    p = tmp_path / "bars.csv"
    df.to_csv(p, index=False)
    return p


def test_shadow_journals_separate_file_only(tmp_path, monkeypatch):
    # Subject is journal separation, not strategy output: the
    # swing engine honestly produces zero trades on the old
    # 2024-10..2025-04 slice under current gates, so the trade
    # source is stubbed with one known trade and the journal
    # contract is pinned exactly (and fast).
    import scripts.paper_mtf12_shadow as shadow_mod
    trade = {"direction": 1, "entry": 2000.0, "stop": 1990.0,
             "exit_price": 2020.0, "exit_reason": "target",
             "r_net": 1.955, "fractional_units": 0.012,
             "oanda_1unit_feasible": False, "session": "London",
             "regime": "trend"}
    monkeypatch.setattr(
        shadow_mod, "run_mtf12_backtest",
        lambda frames, preset, start_balance=12.0: {
            "trades": [trade],
            "summary": {"total_trades": 1, "total_R": 1.955,
                        "dollar_pnl": 0.2346},
            "feasible_1unit": {"total_trades": 0}})
    csv_path = _bars(tmp_path)
    shadow = tmp_path / "shadow.jsonl"
    live = tmp_path / "live.jsonl"
    live.write_text('{"type": "trade", "trade_id": "t-1"}\n')
    summary = run_shadow(csv_path=csv_path, preset="swing",
                         balance=12.0, journal_path=shadow)
    assert summary["balance"] == 12.0
    assert summary["journal_path"] == str(shadow)
    assert summary["trades"] >= 1
    # Live journal untouched.
    assert live.read_text() == '{"type": "trade", "trade_id": "t-1"}\n'
    # Shadow journal: one record per trade, $12 fields present.
    lines = [json.loads(x) for x in shadow.read_text().splitlines() if x.strip()]
    assert len(lines) == summary["trades"]
    for rec in lines:
        assert rec["type"] == "mtf12_shadow_paper"
        assert rec["start_balance"] == 12.0
        assert rec["risk_money"] == 0.12
        assert "oanda_1unit_feasible" in rec


def test_shadow_unknown_preset_rejected(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        run_shadow(csv_path=_bars(tmp_path), preset="nope",
                   balance=12.0, journal_path=tmp_path / "s.jsonl")
