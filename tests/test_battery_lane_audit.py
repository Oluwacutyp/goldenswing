"""Battery lane 2026-12-13 regressions.

Full-suite run on main 67d1e19 found the engine could not start
on real MT5-shaped frames: the feed names its index "_ts" and
the reader assigned a "_ts" column then sorted by it — pandas
calls that ambiguous and startup died at featurizing.  The desk
also rejected targetless (empty-ladder) hot-scalp proposals as
degenerate, and the RS peer fetch crashed when yfinance was
absent instead of degrading to a missing peer.
"""
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.backtest.data import fetch_series_h1
from goldenswing.execution.consolidated_desk import DeskProposal, classify_trade_risk
from goldenswing.execution.mt5_runner import _sig_alert_id
from goldenswing.reader.reader import MarketReader


def _mt5_frame(n=60):
    idx = pd.date_range("2026-01-01", periods=n, freq="h",
                        tz="UTC", name="_ts")
    close = [2000.0 + i * 0.1 for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + 1 for c in close],
         "low": [c - 1 for c in close], "close": close,
         "volume": [100.0] * n}, index=idx)


def test_reader_reads_mt5_shaped_frame_with_ts_index_name():
    states = MarketReader().read(_mt5_frame())
    assert len(states) == 60


def test_reader_reads_frame_with_stale_ts_column():
    df = _mt5_frame()
    df["_ts"] = df.index
    states = MarketReader().read(df)
    assert len(states) == 60


def test_targetless_proposal_is_absent_not_degenerate():
    p = DeskProposal(playbook="hot_scalp", direction=1,
                     entry=2001.8, stop=1991.85, tp1=None,
                     invalidation="close beyond 1991.85")
    assert p.degenerate_reason() == ""
    assert p.tp1_r() is None
    risk = classify_trade_risk(p)
    assert "degenerate_geometry" not in risk.factors
    assert "tp1_below_floor" not in risk.factors


def test_wrong_side_tp1_still_degenerate():
    p = DeskProposal(playbook="x", direction=1, entry=100.0,
                     stop=99.0, tp1=99.5,
                     invalidation="close beyond 99")
    assert p.degenerate_reason() == "tp1 is not ahead of entry"


def test_signal_identity_uses_bar_timestamp():
    sig = SimpleNamespace(
        index=31, timestamp=pd.Timestamp("2026-01-01 02:35",
                                         tz="UTC"))
    assert _sig_alert_id("qm_m5", sig) == \
        "MT5-qm_m5-2026-01-01 02:35:00+00:00"
    bare = SimpleNamespace(index=31)
    assert _sig_alert_id("qm_m5", bare) == "MT5-qm_m5-31"


def test_peer_fetch_missing_yfinance_is_missing_peer(tmp_path,
                                                     monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_yf(name, *a, **k):
        if name == "yfinance":
            raise ModuleNotFoundError("No module named 'yfinance'")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_yf)
    assert fetch_series_h1("SI=F", tmp_path / "si.csv") is None


def test_intelligence_wrong_side_geometry_is_named_no_signal():
    # range_qm neckline break can close past mid: target behind
    # entry. Not an engine error, not a tradeable setup.
    from goldenswing.intelligence.playbooks import _candidate_to_setup
    sig = SimpleNamespace(direction=-1, entry_ref=99.0,
                          invalidation=101.0, targets=[100.0],
                          timestamp=pd.Timestamp("2026-01-01",
                                                 tz="UTC"))
    cand = SimpleNamespace(outcome=SimpleNamespace(signal=sig))
    frame = _mt5_frame(10)
    with pytest.raises(ValueError, match="ahead"):
        _candidate_to_setup("range_qm", cand, frame,
                            pd.Timestamp("2026-01-01", tz="UTC"))

def test_ob_frame_cache_key_survives_id_reuse():
    from goldenswing.playbooks.ob_definitions import _frame_key
    a = _mt5_frame(60)
    a["time"] = a.index
    b = _mt5_frame(61)
    b["time"] = b.index
    ka, kb = _frame_key(a), _frame_key(b)
    assert ka != kb
    # Same length/stamps but different prices also miss.
    c = a.copy()
    c.loc[c.index[-1], "close"] = 9999.0
    assert _frame_key(c) != ka
