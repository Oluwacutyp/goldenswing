"""ROSTER Wave-3 Group G — narrative (§16): the chain's own ladder.

Audit §16: narrative is the ONLY complete chain and the ONLY
TP1/TP2/TP3 ladder in the roster — but ``candidates()`` discards
the STATE 5 plan by routing through ``simulate_signal_v2``, there
are no validation numbers, single-frame degraded mode is
documented-not-guarded, and the score is hardcoded 72.0.

Fix (wiring, not a new design):
  (a) route narrative candidates through the STATE 5 plan's own
      TP1/TP2/TP3 (``rr_tp2 >= 2.0`` floor, re-measured on the
      actual fill) instead of v2 — ``exit_mode="ladder"``; the
      control (v2) stays the default until the A/B in
      ``prove/narrative/`` adopts the ladder OOS;
  (b) measurement lives in ``prove/narrative/ab_narrative.py``
      (control vs ladder, same window, same signal set);
  (c) REFUSE to fire in single-frame degraded mode (no HTF leg
      attached) — a chain without its HTF leg is not the chain;
  (d) score from chain strength instead of hardcoded 72.0 —
      UNCALIBRATED (``SCORE_CALIBRATED = False``) until an OOS
      calibration exists; the score must not rank against the
      anchor's measured 60 until then.

Hard invariants untouched: 15% drawdown halt, max positions 3,
max consecutive losses 6, friction gate.  No gate loosened.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.live.narrative import ENTRY, NarrativeState
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.narrative import (
    DEFAULT_EXIT_MODE,
    LADDER_ADOPTED,
    SCORE_CALIBRATED,
    NarrativePlaybook,
    chain_score,
)

PB = NarrativePlaybook()


def _df(n=120, start=2000.0, step=0.0):
    """Synthetic flat H1 bars around ``start`` (step 0 by default)."""
    idx = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    close = start + step * np.arange(n, dtype=float)
    df = pd.DataFrame({
        "open": close - 0.2, "high": close + 0.5,
        "low": close - 0.5, "close": close,
        "volume": np.full(n, 100.0)})
    df.index = idx
    return df


def _rising_to(df, t, levels, entry_open=None):
    """Rewrite bars after ``t`` so price rises through ``levels``.

    Bar t+1 opens at ``entry_open`` (the fill); each later bar's
    high clears the next level in turn.  Returns the edited frame.
    """
    df = df.copy()
    if entry_open is not None:
        df.loc[df.index[t + 1], "open"] = entry_open
        df.loc[df.index[t + 1], "close"] = entry_open
        df.loc[df.index[t + 1], "high"] = entry_open + 0.5
        df.loc[df.index[t + 1], "low"] = entry_open - 0.5
    for j, lv in enumerate(levels):
        k = t + 2 + j
        df.loc[df.index[k], "open"] = lv - 1.0
        df.loc[df.index[k], "close"] = lv + 0.5
        df.loc[df.index[k], "high"] = lv + 1.0
        df.loc[df.index[k], "low"] = lv - 2.0
    return df


def _entry_state(*, direction=1, price=2000.0, stop=1990.0,
                 targets=(2010.0, 2020.0, 2030.0), atr=5.0,
                 freshness=None, displacement=None,
                 confirm=None, sweep=None, zone=None):
    """An ENTRY NarrativeState carrying a STATE 5 plan."""
    st = NarrativeState(state=ENTRY, direction=direction)
    st.entry = {"price": price, "stop": stop,
                "targets": list(targets), "atr": atr,
                "entry_type": "limit"}
    st.zone = zone if zone is not None else {
        "level": 1995.0, "tf": "H4", "side": "support",
        "score": 80.0}
    st.sweep = sweep if sweep is not None else {
        "kind": "valid_sweep", "wick": 1988.0, "edge": 1995.0}
    st.displacement = displacement if displacement is not None else {
        "valid": True, "strength": "strong", "move_atr": 2.0,
        "fvg": {"top": 2002.0, "bottom": 1998.0}}
    st.confirm = confirm if confirm is not None else {
        "decision": "confirm", "fvg": {"top": 2002.0,
                                        "bottom": 1998.0}}
    st.freshness = freshness if freshness is not None else {
        "effective_score": 80.0, "tier": "major", "touches": 0}
    st.sweep_confirmed = True
    return st


@pytest.fixture
def stub_chain(monkeypatch):
    """Pin the chain machine to a chosen ENTRY state.

    The guard under test is the PLAYBOOK's — whether it fires
    without an HTF leg, which ladder it routes through, and what
    score it reports — so the machine itself is stubbed and the
    playbook's own wiring is what the tests exercise.
    """
    holder = {}

    def _set(state):
        holder["state"] = state

    def _fake(self, frames, state=None):
        return holder["state"]

    monkeypatch.setattr(NarrativePlaybook, "_chain_state", _fake)
    return _set


def _ctx(df):
    return EngineContext(df=df, states=[], years=2.0)


# ---------------------------------------------------------- §16c degraded

def test_degraded_single_frame_refused(stub_chain):
    """§16c (audit's first preference): REFUSE in degraded mode.

    A bare single frame — no multi-TF stack attached — is not the
    chain, even when the machine reports ENTRY.  Old behaviour:
    candidates() fired (v2 outcome) and live_signal() returned
    the signal.
    """
    stub_chain(_entry_state())
    df = _df()
    assert PB.candidates(_ctx(df)) == []
    assert PB.live_signal([], 0, df=df) == []


def test_degraded_frames_without_htf_refused(stub_chain):
    """§16c: attached frames WITHOUT any HTF leg are still degraded.

    M15/M5 alone cannot arm the HTF zone leg; the HTF leg is
    H4/D1/W1/MN1.  A stack of H1+M15 must not fire.
    """
    stub_chain(_entry_state())
    df = _df()
    df.attrs["frames"] = {"H1": df, "M15": df}
    assert PB.candidates(_ctx(df)) == []
    assert PB.live_signal([], 0, df=df) == []


def test_full_stack_not_degraded(stub_chain):
    """§16c: a stack WITH an HTF leg fires (control arm, unchanged).

    The scan records the ENTRY episode once, at its first bar
    (bar 40 — the scan's warm-up floor), and the control
    simulates forward from there.
    """
    stub_chain(_entry_state())
    df = _df()
    df.attrs["frames"] = {"H1": df, "H4": df, "M15": df}
    cands = PB.candidates(_ctx(df))
    assert len(cands) == 1
    assert cands[0].playbook == "narrative"
    assert cands[0].outcome.entry_index == 41
    assert PB.live_signal([], 0, df=df) != []


def test_tactical_pattern_degraded_refused(stub_chain):
    """§16c: the trigger path refuses degraded bars too."""
    stub_chain(_entry_state())
    assert PB._tactical_pattern(_df(), 1, {}) is None
    assert PB._tactical_pattern({"H1": _df()}, 1, {}) is None


# ------------------------------------------------------------ §16a ladder

def test_ladder_not_yet_adopted_default_is_control():
    """§16a/§16b: the ladder is opt-in until the A/B adopts it OOS.

    Default candidates() must equal the explicit v2 control.
    """
    assert LADDER_ADOPTED is False
    assert DEFAULT_EXIT_MODE == "control"


def test_ladder_banks_plan_targets(stub_chain):
    """§16a: the ladder banks the PLAN's own TP1/TP2/TP3 at 50/25/25.

    Plan: entry 2000, stop 1990 (risk 10), TP1 2010 (+1R),
    TP2 2020 (+2R), TP3 2030 (+3R).  Fill = next open 2000.
    Expected R (before the $0.45/oz cost): 0.5*1 + 0.25*2
    + 0.25*3 = 1.75.  v2 would NOT produce this number (nearest
    pool partial + trail).  Old behaviour: no ladder arm at all.
    """
    stub_chain(_entry_state())
    df = _df(n=130)
    df = _rising_to(df, 40, [2010.0, 2020.0, 2030.0],
                    entry_open=2000.0)
    df.attrs["frames"] = {"H1": df, "H4": df}
    cands = PB.candidates(_ctx(df), exit_mode="ladder")
    assert len(cands) == 1
    oc = cands[0].outcome
    assert oc.exit_reason == "tp3"
    assert oc.tp1_taken and oc.tp2_taken
    assert oc.ladder is True
    assert oc.r_net == pytest.approx(1.75 - 0.45 / 10.0, abs=1e-9)
    # The same signal through the v2 control is a different exit.
    ctrl = PB.candidates(_ctx(df), exit_mode="control")
    assert len(ctrl) == 1
    assert ctrl[0].outcome.ladder is False
    assert ctrl[0].outcome.r_net != pytest.approx(
        oc.r_net, abs=1e-9)


def test_ladder_differs_from_v2_control(stub_chain):
    """§16a: ladder and control are different exits on one signal.

    The ladder banks the plan's legs (``ladder=True``, TP flags
    set, R = 1.75 - cost/risk); the v2 control carries no ladder
    flags.  The two arms are different code paths on the same
    signal — pinned here, measured on the window in prove/.
    """
    stub_chain(_entry_state())
    df = _df(n=130)
    df = _rising_to(df, 40, [2010.0, 2020.0, 2030.0],
                    entry_open=2000.0)
    df.attrs["frames"] = {"H1": df, "H4": df}
    ctrl = PB.candidates(_ctx(df), exit_mode="control")
    assert len(ctrl) == 1
    assert ctrl[0].outcome.ladder is False
    lad = PB.candidates(_ctx(df), exit_mode="ladder")
    assert len(lad) == 1
    assert lad[0].outcome.ladder is True
    assert lad[0].outcome.tp1_taken and lad[0].outcome.tp2_taken
    assert lad[0].outcome.exit_reason == "tp3"
    assert lad[0].outcome.r_net == pytest.approx(
        1.75 - 0.45 / 10.0, abs=1e-9)
    assert lad[0].outcome.r_net != pytest.approx(
        ctrl[0].outcome.r_net, abs=1e-9)


def test_ladder_missing_leg_refused(stub_chain):
    """§16a: a plan missing a leg gets NO ladder (refused, not
    invented).  The control arm still fires — the refusal is
    ladder-specific, and no TP is hand-filled.
    """
    stub_chain(_entry_state(targets=(2010.0, 2020.0)))
    df = _df()
    df.attrs["frames"] = {"H1": df, "H4": df}
    assert PB.candidates(_ctx(df), exit_mode="ladder") == []
    assert len(PB.candidates(_ctx(df), exit_mode="control")) == 1


def test_ladder_null_tp3_leg_refused_not_crash(stub_chain):
    """§16a: a plan whose TP3 was nulled by the opposing-zone
    adjustment (``targets=[tp1, tp2, None]`` — a real STATE 4
    shape) is a missing leg: the ladder refuses, the signal
    builds without crashing, and the control still fires.
    """
    stub_chain(_entry_state(targets=(2010.0, 2020.0, None)))
    df = _df()
    df.attrs["frames"] = {"H1": df, "H4": df}
    sigs = PB.live_signal([], 0, df=df)
    assert len(sigs) == 1
    assert sigs[0].targets == [2010.0, 2020.0]
    assert PB.candidates(_ctx(df), exit_mode="ladder") == []
    assert len(PB.candidates(_ctx(df), exit_mode="control")) == 1


def test_ladder_rr_tp2_floor_on_fill(stub_chain):
    """§16a: the ``rr_tp2 >= 2.0`` floor is a LIVE trade gate,
    re-measured on the actual fill — not just a plan gate.

    Plan TP2 at +1.5R (2020 entry 2000, stop 1990, tp2 2015):
    the plan itself would never be built — but if such targets
    ever reach the playbook, the ladder refuses.  Old behaviour:
    v2 traded it (nearest pool >= 1.0R as a partial).
    """
    stub_chain(_entry_state(targets=(2010.0, 2015.0, 2030.0)))
    df = _df()
    df.attrs["frames"] = {"H1": df, "H4": df}
    assert PB.candidates(_ctx(df), exit_mode="ladder") == []
    assert len(PB.candidates(_ctx(df), exit_mode="control")) == 1


def test_ladder_fill_collapse_refused(stub_chain):
    """§16a: a fill that collapses rr_tp2 below 2.0 refuses.

    Plan rr_tp2 is exactly 2.0 at the plan entry (2000/1990/
    2020) — but the fill gaps to 2005, so on the fill the same
    TP2 is only (2020-2005)/15 = 1.0R.  The ladder refuses;
    the plan's numbers are never re-based to the fill.
    """
    stub_chain(_entry_state())
    df = _df(n=130)
    df = _rising_to(df, 40, [2010.0, 2020.0, 2030.0],
                    entry_open=2005.0)
    df.attrs["frames"] = {"H1": df, "H4": df}
    assert PB.candidates(_ctx(df), exit_mode="ladder") == []
    assert len(PB.candidates(_ctx(df), exit_mode="control")) == 1


# ------------------------------------------------------------ §16d score

def test_score_from_chain_strength_not_hardcoded(stub_chain):
    """§16d: the score is computed from chain strength, never 72.0.

    Full chain (4 links, fresh zone, 2.0-ATR displacement) scores
    above a weak chain (1 link, stale zone, 0.5-ATR displacement)
    — the ordering, not any hand-set threshold, is what is pinned.
    """
    full = _entry_state()
    weak = _entry_state(
        zone={}, sweep={}, displacement={"valid": False,
                                         "strength": "none",
                                         "move_atr": 0.5},
        confirm={"decision": "wait_fvg"},
        freshness={"effective_score": 10.0, "tier": "noise"})
    assert chain_score(full) > chain_score(weak)
    assert chain_score(weak) != 72.0
    assert chain_score(full) != 72.0
    stub_chain(full)
    df = _df()
    df.attrs["frames"] = {"H1": df, "H4": df}
    sigs = PB.live_signal([], 0, df=df)
    assert len(sigs) == 1
    assert sigs[0].score == pytest.approx(chain_score(full))
    cands = PB.candidates(_ctx(df))
    assert cands[0].base_score == pytest.approx(chain_score(full))


def test_score_uncalibrated_marker():
    """§16d: no OOS calibration exists yet — say so plainly.

    The score is structural (links/freshness/displacement), NOT
    fitted to the window; it must not rank against the anchor's
    measured 60 until a calibration study flips this flag.
    """
    assert SCORE_CALIBRATED is False


def test_demoted_to_shadow_zero_entry_window():
    """§16b demotion: the chain fired ZERO times on the full
    recorded validation window (11,987 bars, 0 trades on both
    arms — see ``prove/narrative/ab_narrative.json``), so it
    clears PF 1.10 on neither half and is DEMOTED: live off,
    SHADOW on, ladder unadopted.  ``candidates()`` still runs so
    the shadow book can grade it.
    """
    from goldenswing.playbooks.narrative import SHADOW
    assert PB.live is False
    assert SHADOW is True
    assert LADDER_ADOPTED is False
