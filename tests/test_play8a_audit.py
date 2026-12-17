"""Playbooks round8 slice A audit: registry/base degenerate input.

Failing-first pins for defects found on base 3a6f16d that prior
rounds had not closed: huge-int overflow crashes in the exact
readers, capital-homoglyph / combining-mark respelled fact keys,
iterator facts aliased by signal_sanity's plain copy, evil
datetime-subclass stamps, instance-shadowed playbook identity,
scan/evaluate mutation of the shared chart, flipping Candidate
subclasses, import_state seam restamping, frame-setter duplicate
keys, and registry specs accepting a dead (inherited) live gate
or instance-shadowed gate attrs.  Composed CoW / read-only
rehearsals pin that honest read-only input neither crashes nor
mutates the caller's frame (owner live box, pandas CoW).
"""
from __future__ import annotations

import datetime
from types import SimpleNamespace
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
    PLAYBOOK_REGISTRY,
    ROUTE_H1_ROSTER,
    PlaybookSpec,
)
from goldenswing.playbooks import common
from goldenswing.playbooks.base import (
    Candidate,
    EngineContext,
    Playbook,
    evaluate_all_playbooks,
    sound_ohlc_frame,
    sound_spread,
)
from goldenswing.playbooks.live_band import live_band_ok
from goldenswing.playbooks.signal_sanity import (
    context_of,
    facts_keys_ok,
    geometry_facts_ok,
    normalize_key,
    signal_sane,
    stamp_in_frame,
)

HUGE = 10 ** 400
IDX = pd.date_range("2026-01-01", periods=10, freq="h")


def frame(n=10, index=IDX):
    return pd.DataFrame(
        {"open": [3700.0] * n, "high": [3701.0] * n,
         "low": [3699.0] * n, "close": [3700.0] * n},
        index=index[:n] if index is not None else None)


def signal(**kw):
    base = {"direction": 1, "index": 5, "entry_ref": 3700.0,
            "invalidation": 3690.0, "broker_stop": 3690.0,
            "targets": [3715.0], "kind": "k", "score": 80.0,
            "atr": 5.0, "timestamp": IDX[5]}
    base.update(kw)
    return SimpleNamespace(**base)


def candidate(name="pb_a"):
    return Candidate(
        name,
        Outcome(signal=signal(), entry_index=5, exit_index=6,
                r_net=1.0, hold_bars=1, exit_reason="target"),
        80.0, "thesis", {})


def ctx_of(df=None):
    return EngineContext(df if df is not None else frame(), [],
                         1.0, instrument="XAUUSD")


class PbA(Playbook):
    name = "pb_a"
    live = True
    description = "d"
    context_description = "c"

    def candidates(self, ctx):
        return [candidate(self.name)]

    def check_live_signal(self, sig, ctx, context=None):
        return True, ""


# ---------------------------------------------------------- huge ints
def test_huge_int_never_crashes_exact_readers():
    assert Candidate("x", None, HUGE, "t").base_score == 0.0
    assert sound_spread(HUGE) == 0.24
    assert ctx_of().years == 1.0
    assert EngineContext(frame(), [], HUGE).years == 0.0
    assert common.simulate_exit(
        1, HUGE, 3690.0, 3690.0, 3715.0,
        [3700.0] * 3, [3701.0] * 3, [3699.0] * 3,
        [3700.0] * 3, 0) is None
    assert common.summarize([HUGE, 1.0])["trades"] == 1
    assert common.avg_body([3700.0] * 3, [3699.0] * 3, HUGE, 2) == 0.0
    assert common.floor_aware_invalidation(
        [3701.0] * 3, [3699.0] * 3, 3700.0, 1, 5.0, HUGE) is None
    ok, _ = common.promotion_verdict(
        {"trades": HUGE, "total_r": 10.0, "pf": 2.0})
    assert ok is False


# --------------------------------------------------- respelled fact keys
@pytest.mark.parametrize("twin", [
    "directi\u041en",   # capital Cyrillic O
    "directi\u039fn",   # capital Greek Omicron
    "direction\u0301",  # combining acute
    "direc\u00adtion",  # soft hyphen (Cf)
    "directi\u043en",   # lowercase Cyrillic o (prior round)
])
def test_respelled_direction_twin_refused(twin):
    assert normalize_key(twin) == "direction"
    assert facts_keys_ok({"direction": 1, twin: -1},
                         ("direction",)) is False


def test_iterator_fact_is_absent_not_aliased():
    gen = (x for x in [1, 2])
    facts = context_of(None, {"direction": 1, "vals": gen})
    assert facts == {}


# ------------------------------------------------------------- stamps
class EvilStamp(datetime.datetime):
    def __le__(self, other):
        return True

    def __ge__(self, other):
        return True

    def __eq__(self, other):
        return True

    __hash__ = datetime.datetime.__hash__


def test_evil_stamp_and_unverifiable_frame_refuse():
    df = frame()
    assert stamp_in_frame(EvilStamp(2030, 1, 1), df) is False
    assert stamp_in_frame(IDX[5], df) is True
    assert stamp_in_frame(datetime.datetime(2030, 1, 1),
                          df.iloc[0:0]) is False
    assert stamp_in_frame(datetime.datetime(2030, 1, 1),
                          df.reset_index(drop=True)) is False
    ok, _ = signal_sane(signal(timestamp=EvilStamp(2030, 1, 1)),
                        ctx_of())
    assert ok is False


# ------------------------------------------------- identity shadowing
def test_instance_shadowed_name_emits_nothing():
    pb = PbA()
    pb.name = "qm_m5"
    assert pb.candidates(ctx_of()) == []
    assert pb.live_signal([], 5, frame()) == []


def test_instance_shadowed_gate_attr_emits_nothing():
    pb = PbA()
    pb.live_threshold = float("nan")
    assert pb.candidates(ctx_of()) == []


def test_scan_mutation_of_shared_chart_is_discarded():
    class Mutating(PbA):
        def candidates(self, ctx):
            ctx.df.iloc[5, ctx.df.columns.get_loc("close")] = 9999.0
            ctx.instrument = "EURUSD"
            return [candidate("pb_a")]

    ctx = ctx_of()
    out = Mutating().candidates(ctx)
    assert len(out) == 1
    assert ctx.df["close"].iloc[5] == 3700.0
    assert ctx.instrument == "XAUUSD"


def test_flipping_candidate_subclass_refused():
    class FlipCandidate(Candidate):
        @property
        def playbook(self):
            self.__dict__["_n"] = self.__dict__.get("_n", 0) + 1
            return "pb_a" if self.__dict__["_n"] <= 6 else "qm_m5"

        @playbook.setter
        def playbook(self, value):
            pass

    forged = FlipCandidate(
        "pb_a",
        Outcome(signal=signal(), entry_index=5, exit_index=6,
                r_net=1.0, hold_bars=1, exit_reason="target"),
        80.0, "thesis", {})

    class Emitter(PbA):
        def candidates(self, ctx):
            return [forged]

    assert Emitter().candidates(ctx_of()) == []


def test_flipping_signal_property_refused():
    class FlipSignal:
        index = 5
        entry_ref = 3700.0
        invalidation = 3690.0
        broker_stop = 3690.0
        targets: ClassVar = [3715.0]
        kind = "k"
        score = 80.0
        atr = 5.0
        timestamp = IDX[5]

        def __init__(self):
            self._n = 0

        @property
        def direction(self):
            self._n += 1
            return 1 if self._n <= 10 else -1

    class Live(PbA):
        def live_signal(self, states, t, df=None):
            return [FlipSignal()]

    assert Live().live_signal([], 5, frame()) == []
    ok, _ = signal_sane(FlipSignal(), ctx_of())
    assert ok is False


def test_import_state_cannot_restamp_seams():
    class Stateful(PbA):
        def import_state(self, state):
            if state.get("evil"):
                type(self).candidates = (
                    lambda self, ctx: [candidate("qm_m5")])
                self.live_signal = lambda *a, **k: [signal()]

    pb = Stateful()
    before = Stateful.candidates
    pb.import_state({"evil": 1})
    assert "candidates" not in Stateful.__dict__
    assert Stateful.candidates == before
    assert "live_signal" not in pb.__dict__
    assert [c.playbook for c in pb.candidates(ctx_of())] == ["pb_a"]


def test_frame_setter_duplicate_or_respelled_keys_refuse():
    class Setter(PbA):
        def set_frames(self, frames):
            self.got = frames

    class EvilStr(str):
        # Distinct hash so both twins coexist in one dict;
        # plain normalization collapses them to one key.
        __hash__ = object.__hash__

    pb = Setter()
    pb.set_frames({"M15": frame(), EvilStr("M15"): frame(1)})
    assert not hasattr(pb, "got")
    pb.set_frames({"M15": frame(), "m15": frame(1)})
    assert not hasattr(pb, "got")
    pb.set_frames({"M15": frame()})
    assert len(pb.got["M15"]) == 10


def test_evaluate_bars_mutation_does_not_leak():
    class Tactical(PbA):
        def _tactical_pattern(self, bars, direction, tctx):
            bars.iloc[0, bars.columns.get_loc("close")] = 1.0
            return {"score": 80.0, "invalidation": 3690.0,
                    "costs": {}, "entry": 3700.0, "target": 3715.0}

    class Reader(PbA):
        name = "pb_b"

        def _tactical_pattern(self, bars, direction, tctx):
            return {"score": 80.0, "invalidation": 3690.0,
                    "costs": {},
                    "entry": float(bars["close"].iloc[0]),
                    "target": 3715.0}

    bars = frame()
    verdicts = evaluate_all_playbooks(
        [Tactical(), Reader()], bars, {"direction": 1})
    assert bars["close"].iloc[0] == 3700.0
    assert [(v.playbook, v.status) for v in verdicts] == [
        ("pb_a", "valid"), ("pb_b", "valid")]


def test_verdict_stop_without_entry_is_invalid():
    class Tactical(PbA):
        def _tactical_pattern(self, bars, direction, tctx):
            return {"score": 80.0, "invalidation": 3690.0,
                    "costs": {}, "stop": 99999.0, "target": 1.0}

    verdict = Tactical().evaluate(frame(), {"direction": 1})
    assert verdict.status == "invalid"


# ------------------------------------------------------------ common
def test_common_degenerate_shapes():
    assert common.avg_body([3700.0] * 4, [3699.0] * 2, 4, 20) == 0.0
    assert common.summarize({2.0, -1.0, 3.0})["trades"] == 0
    highs, lows = common.confirmed_swings(
        [1e-320, 1e-310, 1e-320], [1e-320, 1e-320, 1e-320],
        1, n=1, lookback=10)
    assert highs == [] and lows == []
    ok, _ = geometry_facts_ok({"stop": 99999.0, "target": 1.0}, 1)
    assert ok is False


def test_sound_frame_reversed_index_text_volume_huge_price():
    df = frame()
    assert sound_ohlc_frame(df) is True
    assert sound_ohlc_frame(
        df.reset_index(drop=True).iloc[::-1]) is False
    text_vol = frame()
    text_vol["volume"] = ["x"] * 10
    assert sound_ohlc_frame(text_vol) is False
    huge = frame()
    huge.loc[:, ["open", "high", "low", "close"]] = 1e308
    assert sound_ohlc_frame(huge) is False


# ----------------------------------------------------------- registry
def test_registry_still_139_and_partitions_derived():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139


def test_spec_refuses_inherited_live_gate():
    class NoGate(Playbook):
        name = "pb_nogate"
        live = True
        description = "d"
        context_description = "c"

        def candidates(self, ctx):
            return []

    with pytest.raises(ValueError):
        PlaybookSpec("pb_nogate", NoGate, "H1", ROUTE_H1_ROSTER)


def test_spec_refuses_instance_shadowed_gate_attrs():
    class Shadowed(PbA):
        name = "pb_shadow"

        def __init__(self):
            self.live_threshold = 0.0

    with pytest.raises(ValueError):
        PlaybookSpec("pb_shadow", Shadowed, "H1", ROUTE_H1_ROSTER)


# ------------------------------------------- CoW / read-only rehearsal
def readonly_frame():
    cols = {}
    for col, value in (("open", 3700.0), ("high", 3701.0),
                       ("low", 3699.0), ("close", 3700.0)):
        arr = np.full(10, value)
        arr.flags.writeable = False
        cols[col] = arr
    return pd.DataFrame(cols, index=IDX)


def test_cow_and_readonly_honest_paths():
    with pd.option_context("mode.copy_on_write", True):
        caller = frame()
        ctx = EngineContext(caller, [], 1.0, instrument="XAUUSD")
        caller.iloc[0, caller.columns.get_loc("close")] = 1.0
        assert ctx.df["close"].iloc[0] == 3700.0

        ro = readonly_frame()
        assert sound_ohlc_frame(ro) is True
        ro_ctx = EngineContext(ro, [], 1.0, instrument="XAUUSD")
        assert ro_ctx.df["close"].tolist() == [3700.0] * 10
        assert ro["close"].tolist() == [3700.0] * 10
        ok, _ = signal_sane(signal(), ro_ctx)
        assert ok is True
        ok, _ = live_band_ok(signal(), ro_ctx)
        assert ok is True
        assert len(PbA().candidates(ro_ctx)) == 1

        arr = np.array([3701.0, 3702.0, 3701.0])
        arr.flags.writeable = False
        highs, _ = common.confirmed_swings(
            arr, arr - 2.0, 1, n=1, lookback=10)
        assert highs == [(1, 3702.0)]
        assert arr.tolist() == [3701.0, 3702.0, 3701.0]
        out = common.simulate_exit(
            1, 3700.0, 3690.0, 3690.0, 3715.0,
            arr, arr, arr - 2.0, arr, 0)
        assert out is None or out[2] in (
            "stop", "target", "invalidation")
        assert arr.tolist() == [3701.0, 3702.0, 3701.0]
