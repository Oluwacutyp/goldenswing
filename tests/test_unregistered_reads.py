"""Unregistered families wired to a surface (wiring lane)."""
import numpy as np
import pandas as pd

from goldenswing.execution.unregistered_reads import (
    UNREGISTERED_CATALOG,
    unregistered_lines,
)


def _frame(n, start="2026-01-01", freq="15min", seed=1):
    rng = np.random.default_rng(seed)
    close = 4000 + np.cumsum(rng.normal(0, 1.0, n))
    return pd.DataFrame({
        "time": pd.date_range(start, periods=n, freq=freq, tz="UTC"),
        "open": close, "high": close + 1.0, "low": close - 1.0,
        "close": close, "volume": np.ones(n) * 100,
    })


def test_catalog_covers_all_unregistered_families():
    assert set(UNREGISTERED_CATALOG) == {
        "macd_momentum", "owner_method", "sweep_reclaim",
        "sequence_composition", "market_maker"}
    for verdict, record, shape in UNREGISTERED_CATALOG.values():
        assert verdict and record.startswith("gs-") and shape


def test_lines_honest_on_empty_frames():
    lines = unregistered_lines({})
    assert len(lines) == 3
    assert "nothing read" in lines[1]
    assert "nothing read" in lines[2]


def test_lines_read_real_frames():
    frames = {"M15": _frame(1500), "M5": _frame(4500, freq="5min"),
              "H1": _frame(400, freq="1h"), "H4": _frame(250, freq="4h"),
              "D1": _frame(60, freq="1D")}
    lines = unregistered_lines(frames)
    assert lines[0].startswith("owner-method bias")
    assert "unregistered" in lines[0]
    assert lines[1].startswith("sweep-reclaim:")
    assert lines[2].startswith("sequence/MM:")
    assert "read failed" not in " ".join(lines)


def test_unregistered_not_in_registry():
    """Wiring must not register: owner's call stays owner's."""
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    names = {spec.name for spec in PLAYBOOK_REGISTRY}
    assert not (names & set(UNREGISTERED_CATALOG))
    assert len(names) == 139  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # registry count pin, updated as earners register  # Paul setups lane +4 additive = 129
