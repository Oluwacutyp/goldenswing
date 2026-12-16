"""Risk round5 slice C: validity + conviction degenerate audit.

Doctrine pins: validity by conviction re-judged on full
context, never bar-count expiry/checklist; age weight exactly
0.0.  Fail-closed: respelled evidence is one voice, support
stacking cannot outvote an invalidation breach, learned
weights cannot mute force, learning follows the signed
argument (value+force), producers cannot vandalize shared
context, forged conviction tables do not self-certify, and a
dead restored record cannot resurrect.
"""
import copy
import math

import pytest

from goldenswing.execution import conviction as C
from goldenswing.execution import validity as V

# ------------------------------------------------- respelled names

@pytest.mark.parametrize("name", [
    "age\u200b", "ａge", "age.", "age-", "AGE\ufeff",
    "a\u0301ge",  # combining accent: not the age voice either
])
def test_age_respellings_never_argue(name):
    e = V.Evidence(name, 1.0, force=10.0)
    if e.name == "age":
        assert e.value == 0.0 and e.force == 0.0
    else:
        # A non-age respelling must collapse to the single
        # unknown voice, never a fresh identity.
        assert e.name == "unknown"


@pytest.mark.parametrize("name", [
    "structure\u200b", "structure.", "ｓtructure",
    "structure_", "_structure", "structure__",
    "structurе",  # Cyrillic e homoglyph
])
def test_respelled_producer_is_one_voice(name):
    one = V.rejudge(V.ValidityState(prior=0.6),
                    [V.Evidence("structure", -1.0)],
                    V.EvidenceWeights())
    many = V.rejudge(
        V.ValidityState(prior=0.6),
        [V.Evidence("structure", -1.0),
         V.Evidence(name, -1.0)],
        V.EvidenceWeights())
    assert len(many.movers) == 1
    assert many.conviction == pytest.approx(one.conviction)


def test_age_weight_zero_however_spelled_or_restored():
    w = V.EvidenceWeights.from_dict(
        {"weights": {"age\u200b": 4.0, "ａge": 4.0},
         "outcomes": 3})
    assert w.weight("age") == 0.0
    assert V.DEFAULT_WEIGHTS["age"] == 0.0
    state = V.ValidityState(prior=0.6)
    for _ in range(200):  # three weeks of neutral context
        verdict = V.rejudge(
            state, [V.Evidence("age", 0.0, "resting")],
            V.EvidenceWeights())
    assert verdict.alive  # time alone never kills


# --------------------------------------- breach cannot be outvoted

def test_support_stacking_cannot_outvote_breach():
    breach = V.Evidence("invalidation_breach", -1.0, force=-4.0)
    support = [V.Evidence(f"support{i}", 1.0, force=2.0)
               for i in range(50)]
    verdict = V.rejudge(V.ValidityState(prior=0.95),
                        [breach, *support],
                        V.EvidenceWeights())
    assert not verdict.alive


def test_learned_weight_cannot_mute_or_amplify_force():
    breach = [V.Evidence("invalidation_breach", -1.0,
                         force=-4.0)]
    muted = V.EvidenceWeights.from_dict(
        {"weights": {"invalidation_breach": 0.05},
         "outcomes": 999})
    verdict = V.rejudge(V.ValidityState(prior=0.95), breach,
                        muted)
    assert not verdict.alive
    # Force is log-odds added directly: a maxed weight must
    # not quadruple it either.
    plain = V.rejudge(
        V.ValidityState(prior=0.6),
        [V.Evidence("structure", 0.0, force=-2.0)],
        V.EvidenceWeights())
    maxed = V.rejudge(
        V.ValidityState(prior=0.6),
        [V.Evidence("structure", 0.0, force=-2.0)],
        V.EvidenceWeights.from_dict(
            {"weights": {"structure": 4.0}, "outcomes": 9}))
    assert maxed.conviction == pytest.approx(plain.conviction)


def test_positive_move_per_bar_is_bounded():
    # Producer-count alone cannot pin conviction at the cap
    # in one bar, however many distinct names argue.
    verdict = V.rejudge(
        V.ValidityState(prior=0.6),
        [V.Evidence(f"s{i}", 1.0, force=10.0)
         for i in range(100)],
        V.EvidenceWeights())
    assert verdict.conviction < 0.90


# ------------------------------------------------------- learning

def test_learn_follows_signed_argument_not_value_alone():
    # Value +1 with force -10 argued KILL (contribution -9);
    # a valid outcome must not fund that voice.
    w = V.EvidenceWeights()
    w.learn([V.Evidence("structure", 1.0, force=-10.0)],
            conviction=0.5, outcome_valid=True)
    assert w.weight("structure") < 1.0
    # Force-only facts learn too.
    w = V.EvidenceWeights()
    deltas = w.learn(
        [V.Evidence("invalidation_breach", 0.0, force=-4.0)],
        conviction=0.9, outcome_valid=False)
    assert deltas and w.outcomes == 1
    assert w.weight("invalidation_breach") > 1.0


def test_learn_respelled_duplicates_one_step():
    w = V.EvidenceWeights()
    deltas = w.learn(
        [V.Evidence("structure", 1.0),
         V.Evidence("structure\u200b", 1.0)],
        conviction=0.0, outcome_valid=True)
    assert list(deltas) == ["structure"]


# ------------------------------------------- producer vandalism

def test_producer_cannot_vandalize_shared_context():
    def vandal(ctx):
        ctx["extra"].append(
            V.Evidence("invalidation_breach", -1.0,
                       force=-10.0))
        ctx["zone"][0] = 999999.0
        ctx["frames"]["H1"]["close"][-1] = 1.0
        return V.Evidence("vandal", 0.0)

    closes = [100.0] * 10
    ctx = {"direction": 1, "level": 100.0,
           "invalidation": 90.0, "price": 95.0, "atr": 1.0,
           "entry_tf": "H1", "zone": [99.0, 101.0],
           "extra": [],
           "frames": {"H1": {"open": list(closes),
                             "high": [101.0] * 10,
                             "low": [99.0] * 10,
                             "close": closes}}}
    V.register_producer(vandal)
    try:
        ev = V.gather_evidence(ctx)
    finally:
        V._PRODUCERS.remove(vandal)
    assert ctx["zone"] == [99.0, 101.0]
    assert ctx["extra"] == []
    assert closes[-1] == 100.0
    assert all(e.force > -10.0 for e in ev)


def test_producer_cannot_mutate_numpy_frame():
    np = pytest.importorskip("numpy")

    def vandal(ctx):
        ctx["frames"]["H1"]["close"][-1] = 1.0

    closes = np.array([100.0] * 10)
    ctx = {"direction": 1, "level": 100.0,
           "invalidation": 90.0, "price": 95.0, "atr": 1.0,
           "entry_tf": "H1",
           "frames": {"H1": {"close": closes}}}
    V.register_producer(vandal)
    try:
        V.gather_evidence(ctx)
    finally:
        V._PRODUCERS.remove(vandal)
    assert closes[-1] == 100.0


# --------------------------------------- stale price masks breach

def test_frame_close_breach_not_masked_by_intact_price():
    closes = [100.0] * 9 + [80.0]
    ctx = {"direction": 1, "level": 100.0,
           "invalidation": 90.0, "price": 100.0, "atr": 1.0,
           "entry_tf": "H1",
           "frames": {"H1": {"open": [100.0] * 10,
                             "high": [101.0] * 10,
                             "low": [99.0] * 9 + [79.0],
                             "close": closes}}}
    ev = {e.name: e for e in V.gather_evidence(ctx)}
    assert ev["invalidation_breach"].force == -4.0


# ------------------------------------------------- restore forged

def test_from_dict_dead_record_cannot_resurrect():
    dead = V.ValidityState(prior=0.6, log_odds=-3.0,
                           bars_judged=5)
    record = dead.to_dict()
    assert record["alive"] is False
    forged = dict(record, log_odds=3.0)  # flip only log-odds
    restored = V.ValidityState.from_dict(forged)
    assert not restored.alive
    # Honest round-trip stands.
    alive = V.ValidityState(prior=0.6, log_odds=1.0,
                            bars_judged=2)
    assert V.ValidityState.from_dict(
        alive.to_dict()).conviction == pytest.approx(
            alive.conviction)
    # Junk restores to a plain prior, never an extreme.
    for junk in (None, [], {"log_odds": "3"},
                 {"prior": True, "log_odds": float("nan")}):
        state = V.ValidityState.from_dict(junk)
        assert math.isfinite(state.conviction)
        assert state.conviction == pytest.approx(0.6)


# ------------------------------------------------------- aliasing

def test_rejudge_evidence_not_aliased_to_caller_objects():
    ev = V.Evidence("structure", -1.0)
    state = V.ValidityState(prior=0.6)
    verdict = V.rejudge(state, [ev], V.EvidenceWeights())
    object.__setattr__(ev, "value", 1.0)
    object.__setattr__(ev, "force", 10.0)
    assert state.last_evidence[0].value == -1.0
    assert verdict.evidence[0].value == -1.0
    object.__setattr__(verdict.evidence[0], "value", 1.0)
    assert state.last_evidence[0].value == -1.0


def test_history_nested_dicts_not_aliased():
    history = [{"movers": [{"name": "structure"}]}]
    state = V.ValidityState(history=history)
    history[0]["movers"][0]["name"] = "forged"
    assert state.history[0]["movers"][0]["name"] == "structure"


# ------------------------------------------ forged conviction tables

def test_forged_measured_table_does_not_self_certify(
        monkeypatch):
    forged = copy.deepcopy(C.MEASURED_TABLES["inversion"])
    forged.update({"n": 1000000, "overall_win": 0.99,
                   "edges": [10.0, 20.0, 30.0]})
    for row in forged["bins"].values():
        row.update({"n": 250000, "win": 0.99, "conv": 0.99,
                    "mult": 1.0})
    monkeypatch.setitem(C.MEASURED_TABLES, "inversion", forged)
    result = C.calibrated_conviction("inversion", 90.0,
                                     mode="calibrated")
    assert result.multiplier == 1.0
    assert result.conviction == pytest.approx(0.90)


def test_forged_calibration_table_does_not_self_certify(
        monkeypatch):
    forged = {"order_block": (
        {("asian", "d1_up"): (18, 0.99, 100.0)},
        {"asian": (43, 0.99, 100.0)},
        (173, 0.99, 100.0))}
    monkeypatch.setattr(C, "CALIBRATION", forged)
    assert C.conviction_for(
        "order_block", "asian", "d1_up") is None
    assert C.first_touch_validated(
        "order_block", "asian", "d1_up") is False


def test_gate_numbers_must_actually_win(monkeypatch):
    forged = copy.deepcopy(C.MEASURED_TABLES["inversion"])
    forged["gate"].update({"brier_cal": 0.9,
                           "brier_raw": 0.1,
                           "sep_cal": -1.0, "sep_raw": 1.0})
    monkeypatch.setitem(C.MEASURED_TABLES, "inversion", forged)
    result = C.calibrated_conviction("inversion", 90.0,
                                     mode="calibrated")
    assert result.multiplier == 1.0


def test_bin_wins_must_aggregate_to_overall(monkeypatch):
    forged = copy.deepcopy(C.MEASURED_TABLES["inversion"])
    for row in forged["bins"].values():
        row.update({"win": 0.99, "conv": 0.99,
                    "mult": round(
                        0.99 / forged["overall_win"], 4)})
    monkeypatch.setitem(C.MEASURED_TABLES, "inversion", forged)
    result = C.calibrated_conviction("inversion", 90.0,
                                     mode="calibrated")
    assert result.multiplier == 1.0
    assert result.conviction == pytest.approx(0.90)


def test_shipped_tables_still_measure():
    assert C.conviction_for(
        "order_block", "asian", "d1_up")["source"] == "measured"
    result = C.calibrated_conviction("inversion", 90.0,
                                     mode="calibrated")
    assert result.conviction == pytest.approx(0.5671)
    assert result.multiplier == pytest.approx(1.0809)


def test_conviction_result_text_is_journal_safe():
    result = C.ConvictionResult(
        "inv\ud800ersion", 50.0, 0.5, 1.0, "Q1", 10,
        "ok\ud800")
    result.playbook.encode("utf-8")  # must not raise
    result.status.encode("utf-8")
    cell = C.conviction_for("order_block", "a\ud800", "d1_up")
    if cell is not None:
        cell["cell"][0].encode("utf-8")


# --------------------------------------------- composed rehearsal

def test_composed_rehearsal_neutral_lives_breach_dies():
    # Three days neutral/supportive: alive.  Then a close
    # through invalidation amid supportive context and
    # respelled duplicates: dies that bar, movers journaled.
    state = V.ValidityState.from_score(80.0)
    weights = V.EvidenceWeights()
    for _ in range(72):
        verdict = V.rejudge(
            state,
            [V.Evidence("age", 0.0, "resting"),
             V.Evidence("structure", 0.2),
             V.Evidence("structure\u200b", 0.2)],
            weights)
    assert verdict.alive
    ctx = {"direction": 1, "level": 100.0,
           "invalidation": 90.0, "price": 85.0, "atr": 1.0,
           "entry_tf": "H1", "age_bars": 72,
           "extra": [V.Evidence(f"hope{i}", 1.0)
                     for i in range(20)]}
    verdict = V.rejudge(state, V.gather_evidence(ctx), weights)
    assert not verdict.alive
    assert "invalidation_breach" in verdict.kill_detail()
    # Dead is terminal: supportive bars never resurrect.
    verdict = V.rejudge(
        state, [V.Evidence("structure", 1.0)], weights)
    assert not verdict.alive
