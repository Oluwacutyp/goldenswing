"""Narrative lane audit: degenerate inputs fail closed/honest.

A NaN exit R must never journal as fact, a NaN fill must never
build a NaN management ladder, a checksummed-but-type-poisoned
state file must never crash or arm nonsense, and chain_check
must never pass a directionless signal.
"""
import json
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.live.exit import build_journal_entry, partial_r, realized_r
from goldenswing.live.management import plan_management
from goldenswing.live.narrative import (
    ENTRY,
    IDLE,
    MANAGEMENT,
    NarrativeState,
    advance,
    chain_check,
    finalize_exit,
    load_narrative_state,
    mark_entered,
    mark_exited,
    save_narrative_state,
)

NAN = float("nan")
INF = float("inf")


def test_realized_r_nonfinite_is_loud_not_nan():
    with pytest.raises(ValueError):
        realized_r(None, NAN)
    with pytest.raises(ValueError):
        realized_r([{"fraction": NAN, "r": 1.0}], 1.0)
    with pytest.raises(ValueError):
        realized_r([{"fraction": 0.5, "r": INF}], 1.0)
    with pytest.raises(ValueError):
        realized_r([{"fraction": "x", "r": 1.0}], 1.0)
    assert realized_r([{"fraction": 0.5, "r": 1.0}], 2.0) == 1.5


def test_partial_r_nonfinite_is_zero_not_nan():
    assert partial_r(entry_price=100.0, stop=99.0, direction=1,
                     exit_price=NAN) == 0.0
    assert partial_r(entry_price=NAN, stop=99.0, direction=1,
                     exit_price=101.0) == 0.0
    assert partial_r(entry_price=100.0, stop=99.0, direction=1,
                     exit_price=101.0) == 1.0


def test_finalize_nan_r_raises_and_journal_is_strict_json():
    st = NarrativeState(state=MANAGEMENT, direction=1)
    with pytest.raises(ValueError):
        finalize_exit(st, reason="tp", final_r=NAN)
    idle, journal = finalize_exit(
        st, reason="tp", final_r=1.0, pnl_dollars=NAN,
        exit_price=INF)
    assert idle.exit_r == 1.0
    assert journal["pnl_dollars"] is None
    assert journal["exit_price"] is None
    json.dumps(journal, allow_nan=False)  # strict-parseable


def test_journal_entry_sanitizes_poisoned_payload():
    entry = build_journal_entry(
        {"direction": 1, "entry": {"price": NAN},
         "atr_ratio": INF, "narrative": ["ok"]},
        reason="", realized=NAN)
    assert entry["realized_r"] is None
    assert entry["entry"]["price"] is None
    assert entry["atr_ratio"] is None
    assert entry["exit_reason"] == "unknown"
    json.dumps(entry, allow_nan=False)


def test_mark_entered_refuses_degenerate_fill():
    for price, stop, direction in [(NAN, 99.0, 1), (100.0, INF, 1),
                                   (100.0, 99.0, 0),
                                   (100.0, 100.0, 1)]:
        st = NarrativeState(state=ENTRY, direction=direction,
                            entry={"price": 100.0})
        out = mark_entered(st, entry_price=price, stop=stop,
                           targets=[101.0])
        assert out.state == ENTRY  # never MANAGEMENT on a bad fill
        assert not out.management
    st = NarrativeState(state=ENTRY, direction=1,
                        entry={"price": 100.0})
    out = mark_entered(st, entry_price=100.0, stop=99.0,
                       targets=[101.0, NAN])
    assert out.state == MANAGEMENT
    assert out.entry["targets"] == [101.0]
    assert math.isfinite(out.management["tp1"])


def test_plan_management_nan_is_invalid_plan():
    plan = plan_management(direction=1, entry_price=NAN, stop=99.0)
    assert plan.tp1 is None
    assert "invalid" in plan.log


def test_mark_exited_nonfinite_r_is_unknown():
    st = mark_exited(NarrativeState(), reason="sl", r=NAN)
    assert st.exit_r is None


def test_chain_check_directionless_never_complete():
    assert chain_check(NarrativeState(state=ENTRY, direction=0),
                       0)[0] is False
    assert chain_check({"state": NAN, "direction": 1}, 1)[0] is False
    assert chain_check(NarrativeState(state=ENTRY, direction=1),
                       NAN)[0] is False
    assert chain_check(None, 1)[0] is False
    assert chain_check(NarrativeState(state=ENTRY, direction=1),
                       1)[0] is True


def test_from_payload_type_poisoned_is_total():
    st = NarrativeState.from_payload(
        {"state": "x", "direction": 5, "zone": [1, 2],
         "narrative": "abc", "invalidation": NAN,
         "atr_value": INF, "bars_in_state": -5,
         "exit_r": NAN, "management": "nope"})
    assert st.state == IDLE
    assert st.direction == 0
    assert st.zone == {}
    assert st.narrative == []
    assert st.invalidation is None
    assert st.atr_value == 0.0
    assert st.bars_in_state == 0
    assert st.exit_r is None
    assert st.management == {}
    assert NarrativeState.from_payload({"state": 99}).state == IDLE
    assert NarrativeState.from_payload(
        {"state": MANAGEMENT, "direction": -1}).state == MANAGEMENT


def test_save_load_strict_json_roundtrip(tmp_path):
    p = tmp_path / "narrative_state.json"
    st = NarrativeState(state=MANAGEMENT, direction=1,
                        invalidation=NAN, exit_r=INF,
                        atr_value=NAN, zone={"level": NAN})
    save_narrative_state(p, st)
    raw = p.read_text()
    assert "NaN" not in raw and "Infinity" not in raw
    loaded, status, _ = load_narrative_state(p)
    assert status == "ok"
    assert loaded.invalidation is None
    assert loaded.exit_r is None
    assert loaded.zone["level"] is None
    # Non-dict payload is corrupt, never a crash.
    p.write_text("[1, 2, 3]")
    assert load_narrative_state(p)[1] == "corrupt"


def test_describe_degenerate_zone():
    st = NarrativeState(state=1, direction=1, zone={"level": "x"})
    assert "zone" not in st.describe()
    st = NarrativeState(state=1, direction=1, zone={"level": NAN})
    assert "nan" not in st.describe()


def _frame(closes):
    idx = pd.date_range("2026-01-01", periods=len(closes),
                        freq="15min", tz="UTC")
    c = np.array(closes, dtype=float)
    return pd.DataFrame(
        {"open": c, "high": c + 1, "low": c - 1, "close": c,
         "volume": 100.0}, index=idx)


def test_advance_degenerate_frames_hold_state():
    frames = {"M15": _frame([100.0] * 49 + [NAN]),
              "H4": _frame([100.0] * 50)}
    assert advance(NarrativeState(), frames).state == IDLE
    bad = {"M15": pd.DataFrame({"x": [1.0]},
                               index=_frame([100.0]).index)}
    assert advance(NarrativeState(), bad).state == IDLE


def test_thesis_update_degenerate_assessment():
    from goldenswing.execution.judgment_thesis import ThesisKeeper
    tk = ThesisKeeper()
    assert tk.update(None, ts=0.0) == []
    assert tk.update({}, ts=NAN) == []
    assert tk.active is None
