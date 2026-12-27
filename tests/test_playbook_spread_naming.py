"""Playbook remeasure flat-spread naming.

The remeasure scripts charged a flat hardcoded $0.24 price
per trade and printed rows that named no friction basis:
a reader could not tell assumed-median flat pricing from
per-bar measured or symbol-point-bound pricing. Every row
now states spread_price/spread_source (hardcoded flat
assumed unbound, not per-bar measured), and a playbook
instance whose spread is not the
named flat value refuses instead of dressing its rows.
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


m1bos = _load("remeasure_m1bos")
fresh = _load("remeasure_fresh_level")
entry = _load("entry_approach")

EXPECTED = {
    "spread_price": 0.24,
    "spread_source":
        "hardcoded_flat_assumed_unbound_not_per_bar_measured",
}


def _frames(n=8):
    times = pd.date_range("2026-12-01", periods=n, freq="5min",
                          tz="UTC")
    frame = pd.DataFrame({"time": times,
                          "close": [4000.0] * n})
    return {tf: frame for tf in
            ("M1", "M5", "M15", "H1", "H4", "D1")}


class _FakePlaybook:
    spread = 0.24
    trigger_kind = "m1_bos"
    measured = "fake"

    def set_frames(self, **_kw):
        pass

    def candidates(self, _ctx):
        cand = SimpleNamespace(
            entry_index=1,
            outcome=SimpleNamespace(r_net=0.5,
                                    exit_reason="target"))
        return [cand]


def _spec(cls=_FakePlaybook):
    return SimpleNamespace(name="fake_pb",
                           playbook_class=cls)


def _assert_named(row):
    for key, value in EXPECTED.items():
        assert row[key] == value, (key, row)


def test_spread_fields_exact_and_refuses_mismatch():
    assert m1bos.spread_fields() == EXPECTED
    assert m1bos.spread_fields(_FakePlaybook()) == EXPECTED
    for bad in (0.20, 0, None, "0.24", True):
        pb = SimpleNamespace(spread=bad)
        with pytest.raises(ValueError, match="not the named"):
            m1bos.spread_fields(pb)
    with pytest.raises(ValueError, match="not the named"):
        m1bos.spread_fields(SimpleNamespace())


def test_m1bos_row_names_flat_spread():
    row = m1bos.measure(_spec(), _frames())
    _assert_named(row)
    assert row["name"] == "fake_pb" and row["n"] == 1
    assert row["trigger_kind"] == "m1_bos"


def test_fresh_level_row_names_flat_spread(monkeypatch):
    monkeypatch.setattr(fresh, "FreshLevelH4Playbook",
                        _FakePlaybook)
    row = fresh.measure(_frames(), "current", {})
    _assert_named(row)
    assert row["variant"] == "current"


def test_entry_approach_row_names_flat_spread():
    row = entry.measure(_spec(), _frames(), "m1_bos_close")
    _assert_named(row)
    assert row["approach"] == "m1_bos_close"


def test_mismatched_playbook_refuses_row():
    class Wide(_FakePlaybook):
        spread = 0.20

    with pytest.raises(ValueError, match="not the named"):
        m1bos.measure(_spec(Wide), _frames())


def test_population_all_charge_named_flat():
    # Breaker pin: every measured population funnels through
    # _HierarchyBase simulate at spread=0.24; a new eligible
    # class outside that ancestry (heterogeneous inner costs,
    # e.g. harness 0.45) must break this test, not inherit
    # the stamp.
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_REGISTRY)
    from goldenswing.playbooks.hierarchy import _HierarchyBase

    eligible = [s for s in PLAYBOOK_REGISTRY
                if getattr(s.playbook_class, "trigger_kind", "")
                == "m1_bos"]
    assert len(eligible) == 43
    for spec in eligible:
        assert issubclass(spec.playbook_class, _HierarchyBase), \
            spec.name
        pb = spec.playbook_class()
        assert type(pb.spread) is float and pb.spread == 0.24, \
            spec.name
    assert set(entry.WIRE_FAIL_28) <= {s.name for s in eligible}
    for _label, overrides in fresh.VARIANTS:
        assert set(overrides) <= {
            "bias_kind", "trigger_kind", "paul_shape"}
    assert "spread" not in entry.APPROACHES
