"""Funnel lane part 3 (2026-12-12): zero-producer threading.

Narrative was the one true threading zero: no runner path threaded
frames into the playbook, so every production evaluation hit the
degraded single-frame refusal and the chain machine never ran
live.  These tests pin the fix: set_stack_frames threading (the
set_h4_frame idiom) at the playbook, the three runner seams, and
the once-per-advance zone seeding that makes the batch scan
finishable.  The other zero producers (range/vol/qm_m15_daily/
earners) produce under production threading — measured in
gs-funnel-verify/ZERO_RECORD.md, no code change.
"""
import numpy as np
import pandas as pd

import goldenswing.live.narrative as narr
from goldenswing.live.narrative import ENTRY, NarrativeState
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.narrative import NarrativePlaybook


def _df(n=120, freq="h"):
    idx = pd.date_range("2025-01-01", periods=n, freq=freq,
                        tz="UTC")
    close = 2000.0 + np.zeros(n)
    df = pd.DataFrame({
        "open": close - 0.2, "high": close + 0.5,
        "low": close - 0.5, "close": close,
        "volume": np.full(n, 100.0)})
    df.index = idx
    return df


def _entry_state():
    st = NarrativeState(state=ENTRY, direction=1)
    st.entry = {"price": 2000.0, "stop": 1990.0,
                "targets": [2010.0, 2020.0, 2030.0], "atr": 5.0,
                "entry_type": "limit"}
    st.zone = {"level": 1995.0, "tf": "H4", "side": "support",
               "score": 80.0}
    st.sweep = {"kind": "valid_sweep", "wick": 1988.0,
                "edge": 1995.0}
    st.displacement = {"valid": True, "strength": "strong",
                       "move_atr": 2.0,
                       "fvg": {"top": 2002.0, "bottom": 1998.0}}
    st.confirm = {"decision": "confirm",
                  "fvg": {"top": 2002.0, "bottom": 1998.0}}
    st.freshness = {"effective_score": 80.0, "tier": "major",
                    "touches": 0}
    st.sweep_confirmed = True
    return st


def _stub(monkeypatch):
    monkeypatch.setattr(
        NarrativePlaybook, "_chain_state",
        lambda self, frames, state=None: _entry_state())


def test_threaded_stack_fires_bare_refuses(monkeypatch):
    """The production shape: bare H1 frame + threaded stack."""
    _stub(monkeypatch)
    df = _df()
    pb = NarrativePlaybook()
    ctx = EngineContext(df=df, states=[], years=1.0)
    assert pb.live_signal([], len(df) - 1, df=df) == []
    assert pb.candidates(ctx) == []
    # Mislabelled clocks are not an HTF leg (round12 clock
    # check): the same hourly frame wearing H4/M15/D1
    # labels stays degraded.
    pb.set_stack_frames({"H1": df, "H4": df, "M15": df, "D1": df})
    assert pb.live_signal([], len(df) - 1, df=df) == []
    # Properly-spaced threaded stack (production shape).
    pb.set_stack_frames({"H1": df, "H4": _df(40, "4h"),
                         "M15": _df(480, "15min"),
                         "D1": _df(10, "D")})
    assert pb.live_signal([], len(df) - 1, df=df) != []
    assert len(pb.candidates(ctx)) == 1


def test_threaded_without_htf_still_refused(monkeypatch):
    """Threading does not weaken the degraded guard: no HTF leg,
    no fire — the chain is still the chain."""
    _stub(monkeypatch)
    df = _df()
    pb = NarrativePlaybook()
    pb.set_stack_frames({"H1": df, "M15": df, "M5": df})
    assert pb.live_signal([], len(df) - 1, df=df) == []
    pb.set_stack_frames(None)
    assert pb.live_signal([], len(df) - 1, df=df) == []


def test_runner_threads_stack_at_all_seams():
    """Scheduled scan, trigger path and warmup all thread the
    stack into set_stack_frames playbooks (source pin — the
    seams are inside the 30k-line runner; behaviour above is
    the playbook half)."""
    import goldenswing.execution.mt5_runner as runner
    with open(runner.__file__) as f:
        src = f.read()
    assert src.count('hasattr(pb, "set_stack_frames")') == 3


def test_advance_seeds_zones_once(monkeypatch):
    """_major_zones is a pure function of the HTF slices: one
    seeding per advance, not one per transition iteration."""
    calls = []
    orig = narr._major_zones

    def counting(frames):
        calls.append(1)
        return orig(frames)

    monkeypatch.setattr(narr, "_major_zones", counting)
    df = _df(200)
    narr.advance(NarrativeState(),
                 {"H1": df, "H4": df, "M15": df, "D1": df})
    assert len(calls) == 1
