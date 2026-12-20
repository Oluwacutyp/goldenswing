"""Playbooks registry/routing degenerate audit (lane playbooks2).

Every defect here was reproduced on base 2a4259a before the fix:

- ``decay_exempt(junk)`` raised TypeError in the pending-decay
  path; registry lookups coerced names through ``str()``, so an
  object spelling a registered name matched it and a raising
  ``__str__`` crashed the lookup.
- ``PlaybookSpec`` accepted anything: a typo'd route fell out of
  every runner partition (registered, manageable, never
  dispatched), junk clocks, ``manageable="false"`` (truthy),
  ``chart_studies="rsi"`` (iterated as characters downstream).
- ``Playbook.evaluate`` truncated direction with ``int()``
  (1.9/True/"1" were valid trades), raised on junk, and booked
  NaN score / NaN invalidation / inf costs / NaN entry as valid.
- ``evaluate_all_playbooks`` aborted the whole roster on one
  junk member, against its own contract.
- ``canonical_instrument`` passed lowercase/padded/bytes names
  through to trip the validated-universe check.
- Intelligence routing raised on junk names (the unregistered
  error-result branch was dead code), junk frames, and junk
  ``as_of``; ``migration_status`` crashed on junk entries.
- ``summarize`` fabricated PF=inf from empty/NaN books and
  ``promotion_verdict`` cleared the historical bar on NaN.
- ``simulate_exit`` booked target wins on negative prices and
  wrong-side invalidation, raised on NaN max_hold, wrapped
  negative start_idx.
- A persisted ``disabled_playbooks`` bare string silently
  dropped the kill switch; a raising ``__str__`` entry crashed
  config cleaning at startup.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.market_context import role_map_for_playbook
from goldenswing.execution.mt5_config import _clean, unknown_disabled_names
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
    PLAYBOOK_REGISTRY,
    PlaybookSpec,
    decay_exempt,
    management_horizon_for,
    native_tf_of,
    order_route_for,
    policy_params_for,
    spec_for,
    trigger_tf_of,
)
from goldenswing.execution.scenario_book import ScenarioBook, TrackedSetup
from goldenswing.intelligence.playbooks import (
    evaluate_all,
    evaluate_playbook,
    market_states_for,
    migration_status,
    role_map_for,
)
from goldenswing.playbooks.base import (
    Candidate,
    EngineContext,
    Playbook,
    canonical_instrument,
    evaluate_all_playbooks,
    snapshot_trigger_context,
)
from goldenswing.playbooks.common import (
    avg_body,
    promotion_verdict,
    simulate_exit,
    summarize,
)
from goldenswing.playbooks.sweep_reversal import SweepReversalPlaybook

NAN = float("nan")
INF = float("inf")
JUNK = [None, True, 123, 1.5, b"qm_m5", ["qm_m5"], {"a": 1},
        " QM_M5 ", "qm_m5 ", "", NAN]


class _Spells:
    def __str__(self):
        return "qm_m5"


class _Raises:
    def __str__(self):
        raise RuntimeError("boom")


# ---------------------------------------------------------- registry

def test_registry_partitions_cover_every_spec_once():
    assert len(PLAYBOOK_NAMES) == len(PLAYBOOK_REGISTRY) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    classes = [s.playbook_class for s in PLAYBOOK_REGISTRY]
    assert len(set(classes)) == 139


@pytest.mark.parametrize("junk", JUNK + [_Spells(), _Raises()])
def test_registry_lookups_exact_name_only(junk):
    assert spec_for(junk) is None
    assert order_route_for(junk) is None
    assert decay_exempt(junk) is False
    assert native_tf_of(junk) is None
    assert trigger_tf_of(junk) is None
    assert management_horizon_for(junk) == "intraday"


def test_decay_exempt_real_names():
    assert decay_exempt("qm_m5") is True
    assert decay_exempt("native:qm_m5") is False
    assert decay_exempt("sweep_reversal") is False


def test_policy_params_deep_copy():
    params = policy_params_for("standard_scalp_v1")
    params["inherits_standard"] = ()
    params["new"] = 1
    fresh = policy_params_for("standard_scalp_v1")
    assert "new" not in fresh
    assert fresh["inherits_standard"]


def _spec(**over):
    # Strict identity: the spec name must equal the class's own
    # declared name (and live must be True), or construction
    # refuses before any other field is judged.
    base = {"name": "sweep_reversal",
            "playbook_class": SweepReversalPlaybook,
            "native_tf": "H1", "route": "native"}
    base.update(over)
    return PlaybookSpec(**base)


@pytest.mark.parametrize("over", [
    {"route": "typo_route"},
    {"name": ""}, {"name": "Has Caps"}, {"name": None},
    {"playbook_class": None}, {"playbook_class": "Sweep"},
    {"native_tf": "junk"}, {"native_tf": "h1"}, {"native_tf": None},
    {"trigger_tf": "junk"}, {"refinement_tf": "junk"},
    {"validity_bars": 0}, {"validity_bars": NAN},
    {"validity_bars": True}, {"validity_bars": 1.5},
    {"entry_thesis": "junk"}, {"management_horizon": "junk"},
    {"manageable": "false"}, {"reversal": "false"},
    {"anchor_independent": "false"},
    {"chart_studies": "rsi"}, {"chart_studies": ("rsi", "")},
    {"clocks": "junk"}, {"clocks": (("bogus_tf", "H1"),)},
    {"clocks": (("formation_tf", "junk"),)},
    {"flip_premise": None},
])
def test_spec_refuses_degenerate_declaration(over):
    with pytest.raises(ValueError):
        _spec(**over)


def test_spec_normalizes_list_declarations():
    # Census10a: a registered name redeclared with
    # different facts (native route, unknown study) refuses,
    # so list normalization is proven on a probe declaration
    # with a known chart study.
    class _NormalizeProbe(Playbook):
        name = "normalize_list_pb"
        live = True
        description = "d"
        context_description = "c"
        regime_scope = "both"
        session_scope = "any"
        live_threshold = 0.0

        def candidates(self, ctx):
            return []

        def check_live_signal(self, signal, ctx,
                              context=None):
            return True, ""

    spec = PlaybookSpec(
        name="normalize_list_pb",
        playbook_class=_NormalizeProbe, native_tf="H1",
        route="h1_roster", chart_studies=["atr_band"],
        clocks=[("formation_tf", "H1")])
    assert spec.chart_studies == ("atr_band",)
    assert spec.clocks == (("formation_tf", "H1"),)


# -------------------------------------------------------------- base

class _Probe(Playbook):
    name = "probe"

    def __init__(self, found):
        self._found = found

    def candidates(self, ctx):
        return []

    def _tactical_pattern(self, df, direction, ctx):
        if isinstance(self._found, Exception):
            raise self._found
        return self._found


GOOD = {"score": 80, "invalidation": 90.0, "costs": 1,
        "entry": 100.0, "stop": 95.0, "target": 110.0}
DF = pd.DataFrame({"close": [100.0]})


def _evaluate(found, ctx=None):
    return _Probe(found).evaluate(
        DF, ctx if ctx is not None else {"direction": 1})


def test_evaluate_good_pattern_valid():
    verdict = _evaluate({**GOOD})
    assert verdict.status == "valid" and verdict.direction == 1


@pytest.mark.parametrize("direction", [1.9, -1.9, True, "1", "x",
                                       NAN, INF, None, 0, 2])
def test_evaluate_junk_direction_is_absent(direction):
    verdict = _evaluate(dict(GOOD), {"direction": direction})
    assert verdict.status == "pattern_absent"
    assert verdict.direction == 0


@pytest.mark.parametrize("found", [
    "junk", ["x"], 123,
    {**GOOD, "score": NAN}, {**GOOD, "score": INF},
    {**GOOD, "score": "x"}, {**GOOD, "score": True},
    {**GOOD, "score": -1},
    {**GOOD, "invalidation": NAN}, {**GOOD, "invalidation": -5},
    {**GOOD, "costs": -1}, {**GOOD, "costs": INF},
    {**GOOD, "costs": "x"}, {**GOOD, "costs": {"spread": NAN}},
    {**GOOD, "entry": NAN}, {**GOOD, "stop": -1},
    {**GOOD, "target": INF},
    {**GOOD, "stop": 105.0},      # stop on the profit side
    {**GOOD, "target": 95.0},     # target behind entry
    {**GOOD, "invalidation": 105.0},  # invalidation wrong side
    RuntimeError("detector died"),
])
def test_evaluate_corrupt_pattern_invalid(found):
    assert _evaluate(found).status == "invalid"


def test_evaluate_costs_dict_and_empty_allowed():
    assert _evaluate({**GOOD, "costs": {"spread": 0.2}}).status \
        == "valid"
    assert _evaluate({**GOOD, "costs": {}}).status == "valid"


@pytest.mark.parametrize("direction", ["x", NAN, True, -1, 1.9])
def test_evaluate_found_wrong_direction_is_absent(direction):
    verdict = _evaluate({**GOOD, "direction": direction})
    assert verdict.status == "pattern_absent"


def test_evaluate_all_never_aborts_roster():
    # Distinct names: two instances of one named playbook are
    # one vote (play6a dedupe), so the trailing probe carries
    # its own name to prove the roster reaches it.  The name
    # is declared on the class: an instance shadowing its
    # class identity is invalid (round8), not a second vote.
    class _ProbeTail(_Probe):
        name = "probe_tail"

    tail = _ProbeTail(dict(GOOD))
    verdicts = evaluate_all_playbooks(
        [_Probe(dict(GOOD)), "junk", None, tail],
        DF, {"direction": 1})
    assert [v.status for v in verdicts] == [
        "valid", "invalid", "invalid", "valid"]
    assert evaluate_all_playbooks(None, DF, {}) == []
    assert evaluate_all_playbooks("probe", DF, {}) == []


def test_snapshot_degenerate_context():
    assert snapshot_trigger_context(None) == {"direction": 0}
    assert snapshot_trigger_context({"direction": "x"}) == \
        {"direction": 0}
    assert snapshot_trigger_context({"direction": 1.9}) == \
        {"direction": 0}
    snap = snapshot_trigger_context(
        {"trigger_direction": -1, "nested": {"a": [1]}})
    assert snap["direction"] == -1
    snap["nested"]["a"].append(2)


@pytest.mark.parametrize("raw,want", [
    ("XAUUSDm", "XAUUSD"), ("xauusdm", "XAUUSD"),
    (" XAUUSDm ", "XAUUSD"), ("EURUSD", "EURUSD"),
    (None, ""), (123, ""), (b"XAUUSDm", ""), ("", ""),
])
def test_canonical_instrument(raw, want):
    assert canonical_instrument(raw) == want


def test_engine_context_sanitizes_degenerate_fields():
    ctx = EngineContext(df=None, states="junk", years=NAN,
                        start_balance=INF)
    assert isinstance(ctx.df, pd.DataFrame) and ctx.df.empty
    assert ctx.states == [] and ctx.years == 0.0
    assert ctx.start_balance == 10_000.0
    ctx = EngineContext(df=DF, states=("a",), years=2,
                        start_balance=5000)
    assert ctx.states == ["a"] and ctx.years == 2.0


def test_candidate_corrupt_score_absent():
    cand = Candidate(playbook="p", outcome=None,
                     base_score=NAN, thesis=None, context="junk")
    assert cand.base_score == 0.0
    assert cand.thesis == "" and cand.context == {}


# ------------------------------------------------------ intelligence

AS_OF = pd.Timestamp("2026-01-02", tz="UTC")


@pytest.mark.parametrize("junk", JUNK)
def test_role_map_junk_raises_valueerror(junk):
    with pytest.raises(ValueError):
        role_map_for(junk)
    with pytest.raises(ValueError):
        role_map_for_playbook(junk)


def test_evaluate_playbook_unregistered_is_error_result():
    for name in ("junk", None, ["x"], 123):
        result = evaluate_playbook(name, {}, {}, AS_OF)
        assert result.status == "error"
        assert result.role_map is None
        assert result.as_dict()["role_map"] is None


def test_evaluate_playbook_junk_inputs_error_not_raise():
    for frames in (None, "junk", ["x"], {"M5": "junk"}):
        result = evaluate_playbook("qm_m5", frames, None, AS_OF)
        assert result.status == "error"
    for as_of in (None, "junk", pd.NaT):
        result = evaluate_playbook("qm_m5", {}, {}, as_of)
        assert result.status == "error"
        assert "as_of" in result.reason
    result = evaluate_playbook("vol_expansion_escape", None,
                               None, None)
    assert result.status == "error"


def test_evaluate_all_junk_inputs_error_per_playbook():
    results = evaluate_all(None, None, None)
    assert set(results) == set(PLAYBOOK_NAMES)
    assert all(r.status == "error" for r in results.values())


def test_migration_status_total():
    assert migration_status(None)["total"] == 0
    record = migration_status({"a": "junk", "b": None, 123: object()})
    assert record["n_migrated"] == 0
    assert record["n_remaining"] == 3


def test_market_states_for_validates_clock_and_frame():
    frame = pd.DataFrame({"close": [100.0] * 60})
    for tf in (None, "junk", ["H1"], "h1"):
        with pytest.raises(ValueError):
            market_states_for(tf, frame)
    for bad in (None, "junk", 123, pd.DataFrame()):
        with pytest.raises(ValueError):
            market_states_for("H1", bad)


# ------------------------------------------------------------ common

def test_summarize_corrupt_r_absent_not_fabricated():
    for junk in ([], [NAN], [INF], [True], ["1"], ["x"], None,
                 "12", 123):
        summary = summarize(junk)
        assert summary["trades"] == 0
        assert summary["pf"] == 0.0
        assert math.isfinite(summary["total_r"])
    summary = summarize([2.0, -1.0, NAN, "x"])
    assert summary["trades"] == 2 and summary["pf"] == 2.0
    assert summarize([1.0, 2.0])["pf"] == INF  # wins-only book
    assert summarize([0.0, 0.0])["pf"] == 0.0


@pytest.mark.parametrize("summary", [
    {"trades": 30, "total_r": 1.0, "pf": NAN},
    {"trades": 30, "total_r": NAN, "pf": 2.0},
    {"trades": NAN, "total_r": 1.0, "pf": 2.0},
    {"trades": "30", "total_r": 1.0, "pf": 2.0},
    {"trades": True, "total_r": 1.0, "pf": 2.0},
    {}, None, "junk",
])
def test_promotion_verdict_corrupt_never_clears(summary):
    cleared, _ = promotion_verdict(summary)
    assert cleared is False


def test_promotion_verdict_real_bar():
    assert promotion_verdict(
        {"trades": 30, "total_r": 5.0, "pf": 1.5})[0] is True
    assert promotion_verdict(
        {"trades": 30, "total_r": 5.0, "pf": INF})[0] is True
    assert promotion_verdict(
        {"trades": 10, "total_r": 5.0, "pf": 1.5})[0] is False


def test_avg_body_degenerate():
    assert avg_body([101.0, 102.0], [100.0, 100.0], 2) == 1.5
    assert avg_body([NAN, 102.0], [100.0, 100.0], 2) == 2.0
    assert avg_body("junk", [1.0], 1) == 0.0
    assert avg_body([1.0, 2.0], [1.0, 1.0], NAN) == 0.0
    assert avg_body([1.0, 2.0], [1.0, 1.0], True) == 0.0
    assert avg_body([1.0, 2.0], [1.0, 1.0], 2, 0) == 0.0


def _bars(n=6, price=100.0):
    o = np.full(n, price)
    return o, o + 1, o - 1, o.copy()


@pytest.mark.parametrize("kwargs", [
    {"direction": True}, {"direction": 1.9},
    {"entry": -100.0, "stop": -110.0, "invalidation": -105.0,
     "target": -90.0},
    {"invalidation": 200.0},   # wrong side for a long
    {"start_idx": -5}, {"start_idx": NAN},
    {"max_hold": NAN}, {"max_hold": -1}, {"max_hold": 0},
    {"spread": "x"}, {"entry": "100"},
])
def test_simulate_exit_degenerate_voids(kwargs):
    o, h, l, c = _bars()
    args = {"direction": 1, "entry": 100.0, "stop": 90.0,
            "invalidation": 95.0, "target": 120.0, "o": o, "h": h,
            "l": l, "c": c, "start_idx": 0}
    args.update(kwargs)
    assert simulate_exit(**args) is None


def test_simulate_exit_corrupt_bar_voids():
    o, h, l, c = _bars()
    h = h.copy()
    h[2] = INF  # an inf high must not mint a target fill
    assert simulate_exit(1, 100.0, 90.0, 95.0, 120.0,
                         o, h, l, c, 0) is None
    o2, h2, l2, c2 = _bars()
    l2 = l2.copy()
    l2[1] = NAN  # a NaN bar must not skip an intrabar stop
    assert simulate_exit(1, 100.0, 90.0, 95.0, 120.0,
                         o2, h2, l2, c2, 0) is None


def test_simulate_exit_gap_stop_parity_kept():
    # Pinned by tests/test_backtest_parity_lane.py: gap through
    # the stop fills at the open, never at the stop price.
    o = np.array([100.0, 80.0, 80.0])
    h = np.array([101.0, 81.0, 81.0])
    l = np.array([99.0, 79.0, 79.0])
    c = np.array([100.0, 80.0, 80.0])
    outcome = simulate_exit(1, 100.0, 90.0, 95.0, 120.0,
                            o, h, l, c, 0)
    assert outcome is not None and outcome[0] < -1.0


# ---------------------------------------------- config / scenario

def test_disabled_playbooks_bare_string_is_kill_switch():
    cleaned = _clean({"disabled_playbooks": "qm_m5"})
    assert cleaned["disabled_playbooks"] == ["qm_m5"]
    assert unknown_disabled_names(
        {"disabled_playbooks": "qm_m5"}) == []
    assert unknown_disabled_names(
        {"disabled_playbooks": "junk_name"}) == ["junk_name"]


def test_disabled_playbooks_junk_entries_never_crash():
    values = {"disabled_playbooks": ["qm_m5", _Raises(), 123, None]}
    cleaned = _clean(values)
    assert cleaned["disabled_playbooks"] == ["qm_m5"]
    unknown = unknown_disabled_names(values)
    assert "123" in unknown and "None" in unknown
    assert any("_Raises" in name for name in unknown)


def test_scenario_clocks_junk_declaration_does_not_override():
    book = ScenarioBook.__new__(ScenarioBook)
    setup = TrackedSetup(
        setup_id="s1", parent_setup_id="s1",
        playbook="sweep_reversal", route="h1_roster", direction=1,
        entry_ref=100.0, invalidation=90.0, targets=[110.0])
    setup.management = "junk"
    setup.live_context = {"scenario_clocks": {
        "formation_tf": "junk", "trigger_tf": "M15",
        "refinement_tf": None}}
    clocks = book._clocks_for_setup(setup)
    assert clocks["formation_tf"] != "junk"
    assert clocks["trigger_tf"] == "M15"
    assert clocks["refinement_tf"] is None
