"""Remeasure lane: m1_bos entry-mapping fix (play5b) moved entry
from the M5 bar closing BEFORE the intra-bar M1 BOS to the first
M5 close at/after it.  Every registered hierarchy number was
measured with the stale mapping, so all 43 m1_bos earners are
re-measured on the real export through the live classes.

Measurement needs full history, live scan tail-limits setup
frames; the tail is a class attribute so a measurement subclass
widens it without touching live defaults.
"""
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks.base import EngineContext


def _frame(n, freq, start, base=4000.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = base + 0.05 * np.arange(n) + 2.0 * np.sin(np.arange(n) / 3.0)
    return pd.DataFrame({"time": idx, "open": c, "high": c + 0.1,
                         "low": c - 0.1, "close": c})


def _seen_m15_len(pb):
    seen = {}

    def setups(fr):
        seen["m15"] = len(fr["M15"].df)
        return []

    pb._setups = setups
    m5 = _frame(600, "5min", "2026-03-01")
    pb.set_frames(
        m5_df=m5, h1_df=_frame(400, "1h", "2026-02-20"),
        h4_df=_frame(300, "4h", "2026-01-15"),
        d1_df=_frame(300, "1D", "2025-06-01"),
        m15_df=_frame(5000, "15min", "2026-01-01"),
        m1_df=_frame(3000, "1min", "2026-03-01"))
    ctx = EngineContext(
        df=m5.set_index(pd.DatetimeIndex(m5["time"])),
        states=[], years=0.1, instrument="XAUUSD")
    assert pb.candidates(ctx) == []
    return seen["m15"]


def test_live_scan_tail_defaults_unchanged():
    assert H._HierarchyBase._scan_tail == {
        "M1": 30000, "M15": 4000, "H1": 4000}
    assert _seen_m15_len(H.MacdHierM1Playbook()) == 4000


def test_measurement_subclass_widens_scan_tail():
    class Wide(H.MacdHierM1Playbook):
        _scan_tail = {}

    assert _seen_m15_len(Wide()) == 5000


def _script():
    path = (Path(__file__).resolve().parents[1]
            / "scripts" / "remeasure_m1bos.py")
    spec = importlib.util.spec_from_file_location(
        "remeasure_m1bos", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_summarize_halves_pf_wire():
    s = _script().summarize([1.5, -1.0, 1.5, -1.0])
    assert s["n"] == 4
    assert abs(s["exp"] - 0.25) < 1e-12
    assert abs(s["pf"] - 1.5) < 1e-12
    assert s["half1"] == 0.25 and s["half2"] == 0.25
    assert s["wire"] is False  # n < 30
    s = _script().summarize([0.5] * 30)
    assert s["wire"] is True and s["pf"] is None  # no losses
    s = _script().summarize([])
    assert s["n"] == 0 and s["exp"] is None and s["wire"] is False


def test_m5bos_rescue_earners_registered_additive():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_REGISTRY)
    names = [s.name for s in PLAYBOOK_REGISTRY]
    for name in ("qm_m5_hier_m5bos", "ifvg_hier_m5bos",
                 "ha_bearish_harami_m15_hier_m5bos",
                 "cci_hier_m5bos"):
        assert name in names
    # originals never removed/replaced
    for name in ("qm_m5_hier_m1", "ifvg_hier_m1",
                 "ha_bearish_harami_m15_hier_m1", "cci_hier_m1",
                 "macd_hier_m1", "cloud_hier_m1"):
        assert name in names
    assert len(names) == len(set(names)) == 133


def test_measured_strings_are_causal_remeasure():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_REGISTRY)
    for spec in PLAYBOOK_REGISTRY:
        if getattr(spec.playbook_class, "trigger_kind", "") \
                in ("m1_bos", "m5_bos"):
            assert "causal remeasure 2026-12-15" in \
                spec.playbook_class.measured, spec.name
