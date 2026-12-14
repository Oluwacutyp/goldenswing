"""tg3 slice C: coercion is not validation in the narrative chain.

A string/float/bool that merely *coerces* to a valid state,
direction, price or score must never arm the chain, build a
management plan, score points, or narrate a side.  Poisoned
inputs hold/refuse with no crash and no fabricated progress.
"""
import copy
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.alerts.narrator import narrate
from goldenswing.golden.detector import GoldenSignal
from goldenswing.live.narrative import (
    ENTRY,
    EXIT,
    HTF_ZONE_APPROACH,
    IDLE,
    LIQUIDITY_SWEEP,
    MANAGEMENT,
    NarrativeState,
    advance,
    amd_for_state,
    chain_check,
    load_narrative_state,
    mark_entered,
    mark_exited,
    narrative_invalidation,
    save_narrative_state,
)
from goldenswing.playbooks.narrative import (
    NarrativePlaybook,
    _attached_frames,
    _causal_frames,
    _is_degraded,
    _signal_from_state,
    _simulate_state5_ladder,
    chain_score,
)

NAN = float("nan")
INF = float("inf")
HUGE = 10 ** 400


def _frame(n=60, close=2000.0, freq="15min", start="2026-01-01"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.full(n, float(close))
    return pd.DataFrame(
        {"open": c, "high": c + 1.0, "low": c - 1.0, "close": c,
         "volume": np.full(n, 100.0)}, index=idx)


def _frames(n=60):
    return {"M15": _frame(n), "H1": _frame(n, freq="1h"),
            "H4": _frame(60, freq="4h")}


def _entry_state(**kw):
    st = NarrativeState(state=ENTRY, direction=1)
    st.entry = {"price": 2000.0, "stop": 1990.0,
                "targets": [2010.0, 2020.0, 2030.0], "atr": 5.0}
    st.zone = {"level": 1995.0, "top": 1997.0, "bottom": 1993.0,
               "tf": "H4", "side": "support", "score": 80.0}
    st.sweep = {"kind": "valid_sweep", "wick": 1988.0,
                "edge": 1995.0, "bar_pos": 10}
    st.displacement = {"valid": True, "move_atr": 2.0,
                       "fvg": {"top": 2002.0, "bottom": 1998.0}}
    st.confirm = {"decision": "confirm",
                  "fvg": {"top": 2002.0, "bottom": 1998.0}}
    st.freshness = {"effective_score": 80.0}
    st.sweep_confirmed = True
    for k, v in kw.items():
        setattr(st, k, v)
    return st


# ---------------------------------------------------------- 1 chain_check
@pytest.mark.parametrize("state,direction,asked", [
    ({"state": "5", "direction": 1}, None, 1),
    ({"state": 5.0, "direction": 1}, None, 1),
    ({"state": True, "direction": 1}, None, 1),
    ({"state": ENTRY, "direction": "1"}, None, 1),
    ({"state": ENTRY, "direction": 1.0}, None, 1),
    ({"state": ENTRY, "direction": True}, None, 1),
    ({"state": ENTRY, "direction": 1}, None, "1"),
    ({"state": ENTRY, "direction": 1}, None, 1.0),
    ({"state": ENTRY, "direction": 1}, None, True),
    ({"state": INF, "direction": 1}, None, 1),
    ({"state": ENTRY, "direction": INF}, None, 1),
    ({"state": ENTRY, "direction": 1}, None, INF),
    ({"state": ENTRY, "direction": 1}, None, NAN),
    ({"state": ENTRY, "direction": np.int64(1)}, None, 1),
    ({"state": np.int64(ENTRY), "direction": 1}, None, 1),
])
def test_chain_check_exact_ints_only(state, direction, asked):
    ok, reason = chain_check(state, asked)
    assert ok is False
    assert "incomplete" in reason


def test_chain_check_poisoned_object_and_clean():
    st = NarrativeState(state=ENTRY, direction=1)
    assert chain_check(st, 1)[0] is True
    st.state = 5.0
    assert chain_check(st, 1)[0] is False
    st.state, st.direction = ENTRY, True
    assert chain_check(st, 1)[0] is False
    assert chain_check("junk", 1)[0] is False
    assert chain_check({"state": ENTRY, "direction": 1}, -1)[0] is False


# ---------------------------------------------------------- 2 from_payload
def _payload(**kw):
    st = _entry_state()
    st.bars_in_state = 3
    p = st.payload()
    p.update(kw)
    return p


def test_from_payload_clean_roundtrip_stays_armed():
    st = NarrativeState.from_payload(_payload())
    assert st.state == ENTRY and st.direction == 1
    assert st.entry["price"] == 2000.0


@pytest.mark.parametrize("kw", [
    {"state": "5"}, {"state": 5.0}, {"state": True}, {"state": 99},
    {"direction": "1"}, {"direction": 1.0}, {"direction": True},
    {"direction": 0}, {"direction": 2},
    {"version": "1"}, {"version": 1.0}, {"version": True},
    {"version": 2}, {"version": None},
    {"regime_breakout": "false"}, {"regime_breakout": 1},
    {"sweep_confirmed": "true"}, {"late_confirm": 0},
    {"high_vol": "no"}, {"stronger_confirm": 1},
    {"complex_pullback": "false"},
    {"invalidation": "1990"}, {"invalidation": True},
    {"invalidation": INF}, {"exit_r": "1.5"}, {"exit_r": False},
    {"atr_value": "5"}, {"atr_value": True}, {"atr_ratio": NAN},
    {"opposing_atr": "2"}, {"bars_in_state": "3"},
    {"bars_in_state": 3.0}, {"bars_in_state": True},
    {"bars_in_state": -1}, {"regime_lock_remaining_h1": 1.5},
    {"breakout_confirm_count": "2"},
    {"regime_state_version": 1.0},
    {"regime": 123}, {"exit_reason": None}, {"entry_tier": 5},
    {"atr_regime": None}, {"state_narrative": ["x"]},
    {"last_bar_ts": 123}, {"band_entry_ts": True},
    {"regime_since": 5}, {"narrative": "abc"},
    {"narrative": ["ok", 5]}, {"narrative": [None]},
    {"zone": []}, {"zone": "x"}, {"zone": {1: 2}},
    {"zone": {"level": "1995"}}, {"zone": {"level": True}},
    {"zone": {"level": INF}}, {"zone": {"touches": 1.5}},
    {"zone": {"confluence": "yes"}},
    {"sweep": {"bar_pos": "10"}}, {"sweep": {"wick": NAN}},
    {"displacement": {"valid": 1}},
    {"displacement": {"valid": "true"}},
    {"displacement": {"move_atr": "2"}},
    {"displacement": {"fvg": {"top": "2002", "bottom": 1998.0}}},
    {"displacement": {"fvg": []}},
    {"confirm": {"decision": 5}},
    {"confirm": {"fvg": {"top": 2002.0}}},
    {"confirm": {"fvg": {"bottom": True, "top": 2002.0}}},
    {"entry": {"price": "2000", "stop": 1990.0}},
    {"entry": {"price": 2000.0, "stop": True}},
    {"entry": {"price": 2000.0, "stop": 1990.0,
               "targets": "2010"}},
    {"entry": {"price": 2000.0, "stop": 1990.0,
               "targets": [2010.0, "2020"]}},
    {"entry": {"price": 2000.0, "stop": 1990.0,
               "targets": [2010.0, INF]}},
    {"entry": {"plan": {"valid": "true"}}},
    {"freshness": {"effective_score": "80"}},
    {"freshness": {"effective_score": True}},
    {"pending_ambiguous": {"kind": "pending_breakout",
                           "edge": "1995"}},
    {"pending_ambiguous": {"kind": "pending_breakout",
                           "attempt_end_pos": 3.0}},
    {"management": {"tp1": "2010"}},
    {"management": {"partials_taken": "tp1"}},
    {"management": {"trailing_stop": "1995"}},
    {"opposing": {"level": "2100"}},
    {"tp_adjustment": {"tp2": NAN}},
    {"last_exit_journal": {"realized_r": "1"}},
    {"unknown_key": 1},
])
def test_from_payload_poisoned_is_idle_never_armed(kw):
    st = NarrativeState.from_payload(_payload(**kw))
    assert st.state == IDLE, kw
    assert st.direction == 0, kw
    assert not st.entry, kw


def test_from_payload_non_dict_and_missing_legs():
    assert NarrativeState.from_payload(None).state == IDLE
    assert NarrativeState.from_payload([1]).state == IDLE
    # Missing confirm legs: valid types, advance must not crash.
    st = NarrativeState.from_payload(_payload(
        confirm={"decision": "confirm", "fvg": {}}))
    assert st.state == ENTRY
    out = advance(st, _frames())
    assert out.state in (ENTRY, HTF_ZONE_APPROACH)
    st2 = NarrativeState.from_payload(_payload(confirm={}))
    assert advance(st2, _frames()).state in (
        ENTRY, HTF_ZONE_APPROACH)


def test_load_version_exact_int(tmp_path):
    p = tmp_path / "narrative_state.json"
    save_narrative_state(p, _entry_state())
    assert load_narrative_state(p)[1] == "ok"
    import hashlib
    import json
    for version in (True, 1.0, "1"):
        payload = json.loads(p.read_text())
        payload.pop("checksum")
        payload["version"] = version
        raw = json.dumps(payload, sort_keys=True,
                         default=str).encode()
        payload["checksum"] = hashlib.sha256(raw).hexdigest()
        p.write_text(json.dumps(payload))
        assert load_narrative_state(p)[1] == "corrupt", version


# ---------------------------------------------------------- 3 mark_entered
@pytest.mark.parametrize("price,stop,targets", [
    (True, 1990.0, [2010.0]), ("2000", 1990.0, [2010.0]),
    (2000.0, True, [2010.0]), (2000.0, "1990", [2010.0]),
    (2000.0, 2010.0, [2020.0]),      # stop wrong side (long)
    (2000.0, 2000.0, [2010.0]),
    (2000.0, 1990.0, [1995.0]),      # target wrong side
    (2000.0, 1990.0, [2000.0]),
    (2000.0, 1990.0, "2010"),        # char-split targets
    (2000.0, 1990.0, [True]), (2000.0, 1990.0, ["2010"]),
    (2000.0, 1990.0, [2030.0, 2010.0]),  # unordered
    (2000.0, 1990.0, {"tp": 2010.0}),
    (HUGE, 1990.0, [2010.0]), (2000.0, 1990.0, [HUGE]),
])
def test_mark_entered_refuses_coerced_or_wrong_side(price, stop,
                                                     targets):
    st = _entry_state()
    out = mark_entered(st, entry_price=price, stop=stop,
                       targets=targets)
    assert out.state == ENTRY
    assert not out.management


def test_mark_entered_short_geometry_and_clean():
    st = _entry_state(direction=-1)
    out = mark_entered(st, entry_price=2000.0, stop=1990.0,
                       targets=[1980.0])
    assert out.state == ENTRY  # stop wrong side for short
    st = _entry_state(direction=-1)
    out = mark_entered(st, entry_price=2000.0, stop=2010.0,
                       targets=[1990.0, 1980.0, None])
    assert out.state == MANAGEMENT
    assert out.entry["targets"] == [1990.0, 1980.0]


@pytest.mark.parametrize("kw", [
    {"entry": "junk"}, {"entry": []},
    {"entry": {"plan": {"valid": False}}},
    {"entry": {"plan": "junk"}},
    {"direction": True}, {"direction": 1.0}, {"direction": "1"},
    {"late_confirm": "false"}, {"high_vol": 1},
    {"entry_tier": 5}, {"opposing": "junk"},
    {"opposing": {"level": "2100"}}, {"atr_value": "5"},
    {"atr_ratio": "2"}, {"atr_ratio": NAN},
])
def test_mark_entered_poisoned_state_no_crash_no_partial(kw):
    st = _entry_state(**kw)
    out = mark_entered(st, entry_price=2000.0, stop=1990.0,
                       targets=[2010.0])
    assert out.state == ENTRY, kw
    assert not out.management, kw


# ------------------------------------------- 4 playbook signal / tactical
@pytest.mark.parametrize("kw", [
    {"direction": 0}, {"direction": 2}, {"direction": True},
    {"direction": "1"}, {"direction": 1.0},
    {"state": 5.0}, {"state": "5"},
    {"entry": {}}, {"entry": {"price": 2000.0}},
    {"entry": {"stop": 1990.0, "targets": [2010.0]}},
    {"entry": {"price": "2000", "stop": 1990.0,
               "targets": [2010.0]}},
    {"entry": {"price": True, "stop": 1990.0,
               "targets": [2010.0]}},
    {"entry": {"price": INF, "stop": 1990.0,
               "targets": [2010.0]}},
    {"entry": {"price": 2000.0, "stop": 2010.0,
               "targets": [2020.0]}},
    {"entry": {"price": 2000.0, "stop": 1990.0,
               "targets": [1995.0]}},
    {"entry": {"price": 2000.0, "stop": 1990.0,
               "targets": "2010"}},
    {"entry": {"price": 2000.0, "stop": 1990.0,
               "targets": [True]}},
    {"entry": {"price": 2000.0, "stop": 1990.0, "targets": []}},
    {"zone": "junk"}, {"zone": {"level": "1995"}},
    {"sweep": []}, {"displacement": "x"}, {"confirm": 5},
])
def test_signal_from_state_refuses_junk(kw):
    st = _entry_state(**kw)
    assert _signal_from_state(st, _frame()) is None, kw


def test_signal_from_state_clean_and_index_strict():
    sig = _signal_from_state(_entry_state(), _frame())
    assert sig is not None and sig.direction == 1
    assert sig.score == pytest.approx(chain_score(_entry_state()))
    for bad_index in (1.5, True, "3", -1):
        assert _signal_from_state(
            _entry_state(), _frame(), index=bad_index) is None
    assert _signal_from_state(_entry_state(), None) is None
    assert _signal_from_state(_entry_state(), "junk") is None
    assert _signal_from_state(None, _frame()) is None


def test_tactical_pattern_direction_and_geometry(monkeypatch):
    pb = NarrativePlaybook()
    monkeypatch.setattr(
        NarrativePlaybook, "_chain_state",
        lambda self, frames, state=None: _entry_state())
    frames = {"H1": _frame(freq="1h"), "H4": _frame(freq="4h")}
    out = pb._tactical_pattern(frames, 1, {})
    assert out is not None and out["target"] == 2010.0
    for bad in (0, 2, True, "1", 1.0, NAN, INF, None):
        assert pb._tactical_pattern(frames, bad, {}) is None, bad
    # Direction mismatch with the chain: refused.
    assert pb._tactical_pattern(frames, -1, {}) is None
    # Junk geometry in the chain state: no score-80 fabrication.
    monkeypatch.setattr(
        NarrativePlaybook, "_chain_state",
        lambda self, frames, state=None: _entry_state(
            entry={"price": "2000", "stop": 1990.0,
                   "targets": [2010.0]}))
    assert pb._tactical_pattern(frames, 1, {}) is None
    monkeypatch.setattr(
        NarrativePlaybook, "_chain_state",
        lambda self, frames, state=None: _entry_state(zone="junk"))
    assert pb._tactical_pattern(frames, 1, {}) is None
    assert pb._tactical_pattern("junk", 1, {}) is None
    assert pb._tactical_pattern({"H4": "junk"}, 1, {}) is None


# ---------------------------------------------------------- 5 advance
@pytest.mark.parametrize("kw", [
    {"state": 99}, {"state": "1"}, {"state": 1.0},
    {"state": True}, {"direction": "1"}, {"direction": 1.0},
    {"direction": True}, {"direction": 0},
    {"bars_in_state": "3"}, {"bars_in_state": 1.5},
    {"zone": "junk"}, {"zone": {"level": "2000"}},
    {"sweep": []}, {"confirm": "x"}, {"entry": []},
    {"management": "x"}, {"narrative": "abc"},
    {"regime": 123}, {"late_confirm": "false"},
    {"atr_ratio": "2"}, {"freshness": []},
    {"pending_ambiguous": "x"}, {"opposing": []},
])
def test_advance_poisoned_state_holds_no_mutation(kw):
    st = NarrativeState(state=HTF_ZONE_APPROACH, direction=1,
                        zone={"level": 2000.0, "top": 2002.0,
                              "bottom": 1998.0, "tf": "H4",
                              "side": "support"})
    st.bars_in_state = 4
    for k, v in kw.items():
        setattr(st, k, v)
    before = copy.deepcopy(st.__dict__)
    out = advance(st, _frames())
    assert out.__dict__ == before, kw


def test_advance_junk_frames_hold():
    st = NarrativeState()
    for frames in (None, [], "junk", 5,
                   {"M15": "junk"}, {"M15": [1, 2]},
                   {"M15": _frame().assign(close=True)},
                   {"M15": _frame().assign(close="2000")},
                   {"M15": _frame().drop(columns=["close"])},
                   {"H4": "junk", "M15": _frame()}):
        out = advance(NarrativeState(), frames)
        assert out.state == IDLE and out.bars_in_state == 0, frames
    assert advance(None, _frames()).state == IDLE
    assert advance("junk", _frames()).state == IDLE
    # bool close refused even in an armed state
    st = _entry_state()
    frames = _frames()
    frames["M15"] = _frame().assign(close=True)
    assert advance(st, frames).state == ENTRY
    assert st.bars_in_state == 0


def test_advance_invalidation_nan_fails_closed():
    st = _entry_state(invalidation=NAN)
    out = advance(st, _frames())
    assert out.state == HTF_ZONE_APPROACH
    st = _entry_state(state=MANAGEMENT, invalidation=NAN)
    st.management = {"tp1": 2010.0}
    out = advance(st, _frames())
    assert out.state == EXIT
    ok, _ = narrative_invalidation(
        _entry_state(state=MANAGEMENT, invalidation="1990"),
        _frames())
    assert ok is True
    ok, _ = narrative_invalidation(
        _entry_state(state=MANAGEMENT, invalidation=None),
        _frames())
    assert ok is False


def test_advance_direction_zero_no_fabricated_regime():
    st = NarrativeState(state=HTF_ZONE_APPROACH, direction=0,
                        zone={"level": 2000.0, "top": 2002.0,
                              "bottom": 1998.0})
    out = advance(st, _frames())
    assert out.regime != "breakout_trend"
    assert out.state == HTF_ZONE_APPROACH
    assert out.bars_in_state == 0


def test_advance_missing_confirm_legs_no_crash():
    for confirm in ({}, {"fvg": {}}, {"fvg": {"top": 2002.0}},
                    {"fvg": {"bottom": "1998", "top": 2002.0}},
                    {"fvg": {"bottom": NAN, "top": 2002.0}}):
        st = _entry_state(confirm=confirm)
        out = advance(st, _frames())
        assert out.state in (ENTRY, HTF_ZONE_APPROACH), confirm


# ---------------------------------------------------------- 6 ladder
def _sig(**kw):
    d = {"index": 10,
         "timestamp": pd.Timestamp("2026-01-01", tz="UTC"),
         "direction": 1, "score": 80.0, "kind": "narrative",
         "factors": [], "entry_zone": (2000.0, 2000.0),
         "entry_ref": 2000.0, "invalidation": 1990.0,
         "targets": [2010.0, 2020.0, 2030.0], "atr": 5.0}
    d.update(kw)
    return GoldenSignal(**d)


def test_ladder_clean_still_works():
    oc = _simulate_state5_ladder(_frame(120, freq="1h"), _sig())
    assert oc is not None and math.isfinite(oc.r_net)


@pytest.mark.parametrize("kw", [
    {"direction": 0}, {"direction": 2}, {"direction": True},
    {"direction": "1"}, {"direction": 1.0},
    {"index": 10.5}, {"index": True}, {"index": "10"},
    {"index": -1}, {"invalidation": NAN}, {"invalidation": INF},
    {"invalidation": True}, {"invalidation": "1990"},
    {"targets": "2010"}, {"targets": [2010.0, "2020", 2030.0]},
    {"targets": [2010.0, True, 2030.0]},
    {"targets": [2010.0, INF, 2030.0]},
    {"targets": [2010.0, NAN, 2030.0]},
])
def test_ladder_refuses_junk(kw):
    assert _simulate_state5_ladder(
        _frame(120, freq="1h"), _sig(**kw)) is None, kw


def test_ladder_junk_frame_and_exits():
    df = _frame(120, freq="1h")
    assert _simulate_state5_ladder(None, _sig()) is None
    assert _simulate_state5_ladder("junk", _sig()) is None
    assert _simulate_state5_ladder(df, None) is None
    bad = df.copy()
    bad.loc[bad.index[11], "open"] = INF
    assert _simulate_state5_ladder(bad, _sig()) is None
    bad2 = df.copy()
    bad2["close"] = "2000"
    assert _simulate_state5_ladder(bad2, _sig()) is None
    from goldenswing.backtest.harness import ExitConfig
    ex = ExitConfig()
    ex.horizon = "72"  # mutated after construction sanitizes
    assert _simulate_state5_ladder(df, _sig(), ex) is None
    ex = ExitConfig()
    ex.cost = NAN
    assert _simulate_state5_ladder(df, _sig(), ex) is None
    assert _simulate_state5_ladder(df, _sig(), exits="junk") is None


# ---------------------------------------------------------- 7 causal frames
def test_causal_frames_never_widens():
    df = _frame(60)
    ts = df.index[30]
    out = _causal_frames({"M15": df}, ts)
    assert len(out["M15"]) == 31
    assert out["M15"].index.max() <= ts
    # junk ts: refuse everything, never the full frame
    for bad_ts in (None, "garbage", 123, True, NAN):
        assert _causal_frames({"M15": df}, bad_ts) == {}, bad_ts
    # unsorted index: excluded, no future bars leak
    shuffled = df.iloc[::-1]
    assert _causal_frames({"M15": shuffled}, ts) == {}
    # tz mismatch: excluded, not widened
    naive = df.copy()
    naive.index = naive.index.tz_localize(None)
    assert _causal_frames({"M15": naive}, ts) == {}
    causal = _causal_frames({"M15": "junk", "H1": df}, ts)
    assert set(causal) == {"H1"} and len(causal["H1"]) == 31
    assert _causal_frames(None, ts) == {}
    assert _causal_frames("junk", ts) == {}


# ---------------------------------------------------------- 8 narrator
def test_narrator_direction_exact_int():
    for direction in (1.0, True, np.bool_(True), np.int64(1),
                      "1", 2, 0):
        out = narrate({"direction": direction, "score": 50,
                       "factors": ["BOS confirms the sweep reversal"]})
        assert "in control" not in out, direction


def test_narrator_targets_finite_bool_gated():
    base = {"direction": 1, "factors": [
        "trend-aligned continuation (up)",
        "room to next liquidity pool: 1.4x ATR"]}
    for targets in ("2010", [True], ["2010"], [INF], [NAN],
                    [HUGE], {"t": 2010.0}, 2010.0):
        out = narrate({**base, "targets": targets})
        assert "T1 at" not in out, targets
        assert "inf" not in out.lower()
    out = narrate({**base, "targets": [2010.0]})
    assert "T1 at 2,010.0" in out


def test_narrator_huge_digit_factors_unknown_not_inf():
    big = "9" * 400
    out = narrate({"direction": 1, "score": 50, "factors": [
        f"liquidity sweep of sell-side pool @ {big}, 1 bars ago",
        f"momentum aligned (+{big} ATR)",
        f"displacement {big}x ATR",
        f"room to next liquidity pool: {big}x ATR",
        "trend-aligned continuation (up)"]})
    assert "inf" not in out.lower()
    assert big not in out


def test_narrator_killzone_whitelist():
    out = narrate({"direction": 1, "factors": [
        "trend-aligned continuation (up)", "banana killzone"]})
    assert "banana" not in out
    out = narrate({"direction": 1, "factors": [
        "trend-aligned continuation (up)", "london killzone"]})
    assert "London killzone" in out


def test_narrator_score_exact_clamped_huge_floor():
    assert narrate({"direction": 0, "score": True,
                    "factors": []}) == \
        "Signal fired — see the backing below."
    assert "80" not in narrate({"direction": 0, "score": "80",
                                 "factors": []})
    assert "score" not in narrate({"direction": 0, "score": 250,
                                    "factors": []})
    assert "score" not in narrate({"direction": 0, "score": -5,
                                  "factors": []})
    out = narrate({"direction": 0, "score": HUGE, "factors": []})
    assert out == "Signal fired — see the backing below."


def test_narrator_dict_or_str_factors_refused():
    out = narrate({"direction": 1, "score": 50, "factors": {
        "BOS confirms the sweep reversal": True}})
    assert "in control" not in out
    out = narrate({"direction": 1, "score": 50,
                   "factors": "BOS confirms the sweep reversal"})
    assert "in control" not in out
    # junk items skipped, honest items still narrate
    out = narrate({"direction": 1, "factors": [
        None, 5, b"london killzone",
        "trend-aligned continuation (up)", "london killzone"]})
    assert "London killzone" in out


# ---------------------------------------------------------- 9 describe
def test_describe_junk_no_crash_single_line():
    st = NarrativeState(state=ENTRY, direction=1,
                        zone={"level": HUGE},
                        entry={"price": "2000\nFAKE", "stop": True,
                               "targets": "2010"})
    st.bars_in_state = "3"
    out = st.describe()
    assert "\n" not in out and "FAKE" not in out
    assert "inf" not in out.lower()
    st = NarrativeState(state=IDLE,
                        exit_reason="done\nnarrative: ENTRY LONG")
    out = st.describe()
    assert "\n" not in out
    assert out.count("narrative:") == 1
    for state, direction in ((99, 1), ("5", 1), (5.0, 1),
                             (True, True), (ENTRY, "1"),
                             (ENTRY, 1.0), (ENTRY, 0)):
        st = NarrativeState(state=state, direction=direction,
                            zone={"level": 2000.0},
                            entry={"price": 2000.0, "stop": 1990.0,
                                   "targets": [2010.0, NAN, "x"]})
        out = st.describe()
        assert isinstance(out, str) and "\n" not in out
        assert "nan" not in out.lower()
    st = _entry_state()
    out = st.describe()
    assert "ENTRY" in out and "LONG" in out and "2,000" not in out
    assert "2000.0" in out or "2000" in out


# ---------------------------------------------------------- 10 time junk
def test_band_entry_ts_junk_no_freeze():
    for band in ("garbage", 123, True, "2999-01-01"):
        st = NarrativeState(state=LIQUIDITY_SWEEP, direction=1,
                            zone={"level": 2000.0, "top": 2002.0,
                                  "bottom": 1998.0})
        st.band_entry_ts = band
        out = advance(st, _frames())
        assert out.state == HTF_ZONE_APPROACH, band


def test_last_bar_ts_junk_reanchors_no_recount():
    st = NarrativeState()
    st.last_bar_ts = "garbage"
    st.bars_in_state = 7
    out = advance(st, _frames())
    assert out.bars_in_state == 7  # re-anchor only, no recount
    assert out.last_bar_ts != "garbage"
    out2 = advance(out, _frames())
    assert out2.bars_in_state == 7  # same bar still idempotent
    out3 = advance(out2, _frames(61))
    assert out3.bars_in_state == 8  # next bar counts normally


def test_unknown_state_no_mutation():
    st = NarrativeState(state=99, direction=1)
    st.bars_in_state = 4
    before = copy.deepcopy(st.__dict__)
    advance(st, _frames())
    assert st.__dict__ == before


def test_mark_exited_strict_r_reason():
    for r in (True, "1.5", NAN, INF, HUGE, [1]):
        st = mark_exited(NarrativeState(state=MANAGEMENT),
                         reason="sl", r=r)
        assert st.exit_r is None, r
    st = mark_exited(NarrativeState(state=MANAGEMENT),
                     reason="sl\nFAKE: tp", r=1.5)
    assert st.exit_r == 1.5 and "\n" not in st.exit_reason
    for reason in (None, 123, ["sl"], ""):
        st = mark_exited(NarrativeState(state=MANAGEMENT),
                         reason=reason, r=1.0)
        assert isinstance(st.exit_reason, str) and st.exit_reason
        assert "\n" not in st.exit_reason


def test_amd_exact_int():
    assert amd_for_state(NarrativeState(state=IDLE)) == "accumulation"
    assert amd_for_state(
        NarrativeState(state=LIQUIDITY_SWEEP)) == "manipulation"
    assert amd_for_state(NarrativeState(state=ENTRY)) == "distribution"
    for bad in (True, 1.0, "1", np.int64(2), 99, None):
        assert amd_for_state(NarrativeState(state=bad)) == "unknown"
    assert amd_for_state(None) == "unknown"
    assert amd_for_state("junk") == "unknown"


# ---------------------------------------------------------- 11 score/degraded
def test_chain_score_valid_is_true_only():
    full = _entry_state()
    assert chain_score(full) > 60
    for valid in (1, "true", np.bool_(True), 1.0):
        st = _entry_state()
        st.displacement = {"valid": valid, "move_atr": 2.0}
        assert chain_score(st) == chain_score(full) - 10.0, valid


def test_chain_score_junk_subdicts_no_crash_no_points():
    for kw in ({"zone": "junk"}, {"zone": []}, {"sweep": "x"},
               {"displacement": []}, {"displacement": "x"},
               {"confirm": "confirm"}, {"confirm": []},
               {"freshness": []}, {"freshness": "80"}):
        st = _entry_state(**kw)
        score = chain_score(st)
        assert 0.0 <= score <= 100.0, kw
    st = _entry_state(zone={}, sweep={}, displacement={},
                      confirm={}, freshness={})
    assert chain_score(st) == 0.0
    assert chain_score(None) == 0.0
    assert chain_score("junk") == 0.0
    assert chain_score({}) == 0.0


def test_chain_score_bool_str_numerics_no_points():
    base = _entry_state(zone={}, sweep={}, displacement={},
                        confirm={}, freshness={})
    for fresh in (True, "80", NAN, INF, HUGE):
        st = copy.deepcopy(base)
        st.freshness = {"effective_score": fresh}
        assert chain_score(st) == 0.0, fresh
    for move in (True, "2", NAN, INF, HUGE):
        st = copy.deepcopy(base)
        st.displacement = {"valid": False, "move_atr": move}
        assert chain_score(st) == 0.0, move


def test_degraded_attached_frames_junk_shapes():
    df = _frame(freq="4h")
    assert _is_degraded(frames={"H4": df}) is False
    assert _is_degraded(frames={"H1": df}) is True
    for frames in (None, [], "junk", 5, {"H4": "junk"},
                   {"H4": [1, 2, 3]}, {"H4": None},
                   {"H4": df.iloc[:0]}, {5: df}):
        assert _is_degraded(frames=frames) is True, frames
    for attached in ("junk", [1], 5, {"H4": "junk"}):
        d = _frame()
        d.attrs["frames"] = attached
        assert _attached_frames(d) == {} or all(
            isinstance(v, pd.DataFrame)
            for v in _attached_frames(d).values())
        assert _is_degraded(df=d) is True
    d = _frame()
    d.attrs["frames"] = {"H4": df, "M15": "junk"}
    assert set(_attached_frames(d)) == {"H4"}
    assert _attached_frames(None) == {}
    assert _attached_frames("junk") == {}


def test_duplicate_columns_and_impossible_bars_refused():
    dup = pd.concat([_frame(), _frame()[["close"]]], axis=1)
    assert advance(NarrativeState(), {"M15": dup}).bars_in_state == 0
    assert _is_degraded(frames={"H4": dup}) is True
    bad = _frame()
    bad.loc[bad.index[-1], "high"] = bad["low"].iloc[-1] - 1.0
    assert advance(NarrativeState(),
                   {"M15": bad}).bars_in_state == 0
    assert _simulate_state5_ladder(
        bad.assign(open=2000.0), _sig(index=10)) is None
