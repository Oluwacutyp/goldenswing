"""Census4 slice A audit: registry / census counting / earners.

Degenerate is absent or refused, never counted: a forged spec
(any class, name mismatch, live="false", reserved connected
name, never-expiring validity, duplicate studies/clock roles)
must not register; authority tables must not be mutable into
forged routes/exemptions while census counts stay put; census
counts must not double-count duplicates or stamp blocks with
the wrong bar; earner gates must not pass NaN/string geometry;
preflight/management censuses must not fabricate PASS/counts
from duplicates, huge counts, or a dropped generator.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.execution.census_reads import RECORDED_ONLY_REASONS, census_reads
from goldenswing.live import census_evidence as ce
from goldenswing.live.management_profiles import management_census
from goldenswing.live.preflight import run_preflight
from goldenswing.playbooks.base import Playbook
from goldenswing.playbooks.registered_earners import (
    BreakerSeqPlaybook,
    FvgMidlineHierPlaybook,
    ObMidpointM15Playbook,
)


def _frame(n=80):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    s = np.sin(np.arange(n) / 5.0)
    return pd.DataFrame(
        {"open": 100 + s, "high": 101 + s, "low": 99 + s,
         "close": 100.5 + s}, index=idx)


class _Wrong(Playbook):
    name = "other_pb"
    live = "false"

    def candidates(self, ctx):
        return []


def test_spec_refuses_forged_identity():
    class Fake:
        name = "fake_pb"
        live = True

    for kw in (
            {"name": "fake_pb", "playbook_class": Fake},
            {"name": "wrong_pb", "playbook_class": _Wrong},
            {"name": "hot_scalp", "playbook_class": _Wrong},
            {"name": "arrival_zone", "playbook_class": _Wrong},
            {"name": "wrong_pb", "playbook_class": _Wrong,
                 "validity_bars": 10 ** 30},
            {"name": "wrong_pb", "playbook_class": _Wrong,
                 "chart_studies": ("atr_band", "atr_band")},
            {"name": "wrong_pb", "playbook_class": _Wrong,
                 "chart_studies": ([ ],)},
            {"name": "wrong_pb", "playbook_class": _Wrong,
                 "clocks": (("trigger_tf", "M5"),
                         ("trigger_tf", "H1"))},
            {"name": "wrong_pb", "playbook_class": _Wrong,
                 "chase_skip_atr": 10 ** 400},
            {"name": "wrong_pb", "playbook_class": _Wrong,
                 "flip_premise": "   "}):
        with pytest.raises(ValueError):
            R.PlaybookSpec(native_tf="M15",
                           route=R.ROUTE_NATIVE, **kw)


def test_registry_census_still_consistent():
    assert len(R.PLAYBOOK_REGISTRY) == len(R.PLAYBOOK_NAMES) \
        == len(set(R.PLAYBOOK_NAMES)) == len(R.MANAGEABLE_NAMES)
    parts = (R.ROSTER_SPECS, R.NATIVE_SPECS, R.VOL_SPECS,
             R.TREND_SPECS, R.AUCTION_SPECS, R.REVERSION_SPECS,
             R.SESSION_SPECS)
    assert sum(len(p) for p in parts) == len(R.PLAYBOOK_REGISTRY)
    for spec in R.PLAYBOOK_REGISTRY:
        assert spec.playbook_class.name == spec.name
        assert spec.playbook_class.live is True
        assert R.spec_for(spec.name) is spec


def test_authority_tables_immutable():
    for table, key, val in (
            (R.FLOOR_AUTHORITY, "native:evil", "NO score floor"),
            (R.CONNECTED_ORDER_ROUTES, "evil", "evil_route"),
            (R.MANAGEMENT_POLICIES, "standard_v1", "junk"),
            (R.POLICY_PARAMS, "evil", {}),
            (R.POLICY_PARAMS["standard_v1"], "profile_style",
             "evil"),
            (R._BY_NAME, "evil", R.PLAYBOOK_REGISTRY[0]),
            (RECORDED_ONLY_REASONS, "evil", "x")):
        with pytest.raises(TypeError):
            table[key] = val
    assert R.decay_exempt("evil") is False
    assert R.order_route_for("evil") is None
    assert R.spec_for("evil") is None
    assert R.management_policy_for("sweep_reversal") == \
        ("standard_v1", 1)
    params = R.policy_params_for("standard_v1")
    params["profile_style"] = "mutated"
    assert R.policy_params_for("standard_v1")[
        "profile_style"] == "trend"


def test_census_reads_forged_recorded_refused():
    _, block = census_reads({"status": "recorded"}, 1)
    assert block["status"] == "not_recorded"
    assert block["voted"] == []
    sec = {"status": "recorded"}
    full = {"status": "recorded", "chart_patterns": sec,
            "premium_discount": sec, "breaker_blocks": sec,
            "mitigation_blocks": sec,
            "relative_strength": {"status": "unavailable"},
            "candles": sec}
    _, block = census_reads(full, 1)
    # census5a: bare {"status": "recorded"} sections are
    # content-free — a family claimed read when nothing was.
    assert block["status"] == "not_recorded"


def test_blocks_count_deduped_and_stamped_on_real_bar(monkeypatch):
    blk = {"kind": "breaker", "direction": -1, "top": 101.0,
           "bottom": 99.0, "level": 100.0, "bar_index": 59}
    junk = {"kind": "evil", "direction": 0, "top": -1.0,
            "bottom": -2.0, "level": 500.0, "bar_index": 59}
    monkeypatch.setattr(ce._live_patterns, "breaker_blocks",
                        lambda f: [dict(blk), dict(blk), junk])
    monkeypatch.setattr(ce._live_patterns, "mitigation_blocks",
                        lambda f: [])
    frame = _frame(200)
    breakers, _ = ce.blocks_snapshot(frame)
    assert breakers["count"] == 1
    # bar_index is tail(60)-relative: 59 is the frame's last bar.
    assert breakers["freshest"][0]["bar_ts"] == \
        str(frame.index[-1])


def test_taxonomy_duplicates_and_junk_ages_dropped(monkeypatch):
    hit = {"name": "hammer", "direction": 1, "bar_index": 78,
           "bar_ts": str(_frame().index[78]), "bars_ago": 1}
    monkeypatch.setattr(
        ce, "detect_named_patterns",
        lambda f, window=10: [dict(hit), dict(hit),
                              {**hit, "name": "doji",
                               "bars_ago": -1},
                              {**hit, "name": "star",
                               "bars_ago": 10 ** 9}])
    assert ce._taxonomy(_frame()) == [hit]


def test_earner_gates_refuse_nan_string_bool():
    pb = BreakerSeqPlaybook()
    for ctx in (
            {"entry": float("nan"), "stop": 99.0,
             "target": float("inf"), "direction": True,
             "breaker_seq": {"trigger": "breaker",
                             "conviction": float("nan")}},
            {"entry": "100", "stop": "99", "target": "101.5",
             "direction": "1",
             "breaker_seq": {"trigger": "breaker",
                             "conviction": "9"}},
            "entry stop target direction breaker_seq"):
        ok, _ = pb.check_live_signal(None, None, ctx)
        assert ok is False
    ok, _ = ObMidpointM15Playbook().check_live_signal(
        None, None,
        {"entry": 100.0, "stop": 99.0, "target": 102.0,
         "direction": 1,
         "ob_midpoint_m15": {"trigger": "ob_midpoint",
                             "score": float("nan")}})
    assert ok is False
    ok, _ = FvgMidlineHierPlaybook().check_live_signal(
        None, None,
        {"entry": float("nan"), "stop": 99.0, "target": 101.0,
         "direction": 1, "fvg_midline_hier": {}})
    assert ok is False
    # A sound context still passes.
    ok, _ = pb.check_live_signal(
        None, None,
        {"entry": 100.0, "stop": 99.0, "target": 101.5,
         "direction": 1,
         "breaker_seq": {"trigger": "breaker",
                         "conviction": 3.5}})
    assert ok is True


def test_preflight_counts_not_fabricated():
    snap = {
        "registry": {"total": 10 ** 30,
                     "executing": 10 ** 30, "disabled": []},
        "warm_report": [{"playbook": "qm_m5", "warmed": True}]
        * 133,
        "expected_tfs": ["H1", "H1"],
        "frame_bars": {"H1": 100}}
    by_name = {c.name: c for c in run_preflight(snap)}
    assert by_name["registry"].status == "FAIL"
    assert by_name["warmup"].status == "FAIL"
    assert by_name["timeframes"].status == "FAIL"


def test_management_census_generator_and_forged():
    rec = {"type": "management_verdict", "horizon": "scalp",
           "stall": True, "management_tf": "M5",
           "validity_window_bars": 10}
    out = management_census(iter([rec]))
    assert out["by_horizon"]["scalp"]["verdicts"] == 1
    out = management_census([{**rec, "horizon": 12345},
                             {**rec, "horizon": " scalp "}])
    assert set(out["by_horizon"]) == {"unstamped"}
    out = management_census(
        [{**rec, "validity_window_bars": 10 ** 400}])
    assert out["by_horizon"]["scalp"][
        "validity_window_minutes"] is None
