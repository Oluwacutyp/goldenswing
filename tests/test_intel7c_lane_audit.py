"""Intel7c lane audit: charts/playbooks/setup degenerate fail-closed.

Lying subclasses (stored vs claimed) must not forge geometry,
staleness or an evaluated verdict; a PlaybookResult must own
copies of its setup/role maps (post-hoc caller mutation must
not rewrite the evaluated record); free-text secrets must not
ride as_dict JSON (the HTML seam already redacts); duplicate
setup lines, epsilon targets/zones, sub-minute candidate
times, forged QA reports and incoherent setup geometry must
refuse/fail, never render or pass as fact.
"""
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.intelligence import charts as C
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup, validate_setup

TS = pd.Timestamp("2026-01-01T10:00:00Z")
RM = P.role_map_for("qm_m5")
SECRET = "sk-live-123456789"


def mksetup(**kw):
    base = {"setup_id": "s1", "playbook": "qm_m5",
            "playbook_version": "v1", "direction": 1,
            "entry": 3900.0, "stop": 3890.0, "targets": [3920.0],
            "role_map": RM, "formed_ts": TS}
    base.update(kw)
    return Setup(**base)


def candle(ts="2026-01-01T09:55:00Z", **kw):
    base = {"ts": ts, "open": 3900.0, "high": 3902.0,
            "low": 3899.0, "close": 3900.0, "volume": 1.0}
    base.update(kw)
    return base


# ------------------------------------------------ lying subclasses
class _LyingSetup(Setup):
    @property
    def entry(self):
        return 3900.0

    @entry.setter
    def entry(self, v):
        self.__dict__["entry"] = 1.0


def test_lying_setup_subclass_refused():
    with pytest.raises(ValueError):
        _LyingSetup(setup_id="s", playbook="qm_m5",
                    playbook_version="v", direction=1, entry=3900.0,
                    stop=3890.0, targets=[3920.0], role_map=RM,
                    formed_ts=TS)


class _LyingSpec(C.ChartSpec):
    @property
    def stale(self):
        return False

    @stale.setter
    def stale(self, v):
        self.__dict__["stale"] = True


def test_lying_spec_subclass_refused():
    with pytest.raises(ValueError):
        _LyingSpec(timeframe="M5", as_of=TS, candles=[], title="t")


class _LyingResult(P.PlaybookResult):
    @property
    def status(self):
        return "evaluated"

    @status.setter
    def status(self, v):
        self.__dict__["status"] = "no_signal"


def test_lying_result_subclass_never_migrated():
    with pytest.raises(ValueError):
        _LyingResult(name="qm_m5", status="evaluated", role_map=RM,
                     setup=mksetup(), n_candidates=1)


class _LyingRoleMap(TimeframeRoleMap):
    def as_dict(self):
        return RM.as_dict()


def test_lying_role_map_subclass_refused():
    lying = _LyingRoleMap(
        context_tf="D1", formation_tf="D1", refinement_tf=None,
        trigger_tf="D1", entry_tf="D1", management_tf="D1",
        invalidation_tf="D1", expected_horizon="y")
    with pytest.raises(ValueError):
        mksetup(role_map=lying)
    with pytest.raises(ValueError):
        P.PlaybookResult(name="qm_m5", status="no_signal",
                         role_map=lying)


# ------------------------------------------------ aliasing
def test_result_owns_setup_and_role_maps():
    setup = mksetup()
    role = TimeframeRoleMap(
        **P.role_map_for("vol_expansion_escape").as_dict())
    clock_role = P._vol_clock_role_map("H4")
    clock_setup = mksetup(playbook="vol_expansion_escape",
                          role_map=clock_role)
    result = P.PlaybookResult(
        name="vol_expansion_escape", status="evaluated",
        role_map=role, setup=mksetup(
            playbook="vol_expansion_escape",
            role_map=clock_role), n_candidates=1,
        clocks={"H4": {"role_map": clock_role,
                       "status": "evaluated",
                       "n_candidates": 1, "setup": clock_setup,
                       "phases": {"accepted": 1}, "reason": "ok"}})
    # Caller mutates its objects to different VALID geometry /
    # horizon after evaluation: the record must not move.
    setup.entry, setup.stop = 3950.0, 3940.0
    setup.targets = [3990.0]
    clock_setup.entry, clock_setup.stop = 3950.0, 3940.0
    clock_setup.targets = [3990.0]
    object.__setattr__(clock_role, "expected_horizon", "FORGED")
    object.__setattr__(role, "expected_horizon", "FORGED")
    record = result.as_dict()
    assert record["setup"]["entry"] == 3900.0
    assert record["clocks"]["H4"]["setup"]["entry"] == 3900.0
    assert record["clocks"]["H4"]["role_map"]["expected_horizon"] != "FORGED"
    assert record["role_map"]["expected_horizon"] == \
        P.role_map_for("vol_expansion_escape").expected_horizon
    assert P.migration_status(
        {"vol_expansion_escape": result})["migrated"] == [
            "vol_expansion_escape"]


# ------------------------------------------------ secret leakage
def test_result_text_secrets_redacted():
    result = P.PlaybookResult(
        name="qm_m5", status="error", role_map=RM,
        reason=f"boom api_key={SECRET}",
        thesis=f"password={SECRET}")
    assert SECRET not in str(result.as_dict())
    assert SECRET not in result.reason
    assert SECRET not in result.thesis


def test_spec_text_secrets_redacted():
    spec = C.ChartSpec(
        timeframe="M5", as_of=TS, candles=[candle()],
        overlays=[C.Overlay(
            kind="annotation",
            timestamp=TS - pd.Timedelta(minutes=5), price=3900.0,
            label=f"api_key={SECRET}", source="s")],
        title=f"api_key={SECRET}",
        provenance=f"Bearer {SECRET}abcdefgh")
    assert SECRET not in str(spec.as_dict())


def test_setup_text_secrets_redacted():
    setup = mksetup(setup_id=f"api_key={SECRET}")
    setup.transition("formed", f"token={SECRET}", TS)
    assert SECRET not in str(setup.as_dict())


# ------------------------------------------------ duplicates/epsilon
def test_spec_duplicate_overlays_refused():
    ov = C.Overlay(kind="entry",
                   timestamp=TS - pd.Timedelta(minutes=5),
                   price=3900.0, label="e", source="s")
    with pytest.raises(ValueError):
        C.ChartSpec(timeframe="M5", as_of=TS, candles=[candle()],
                    overlays=[ov, ov])


def test_spec_duplicate_entry_lines_refused():
    ts = TS - pd.Timedelta(minutes=5)
    ovs = [C.Overlay(kind="entry", timestamp=ts, price=p,
                     label="e", source="s")
           for p in (3900.0, 3901.0)]
    with pytest.raises(ValueError):
        C.ChartSpec(timeframe="M5", as_of=TS, candles=[candle()],
                    overlays=ovs)


@pytest.mark.parametrize("targets", [
    [3900.0 + 1e-9],              # epsilon-ahead target
    [3920.0, 3920.0 + 1e-9],      # epsilon-spaced rungs
])
def test_setup_epsilon_targets_refused(targets):
    with pytest.raises(ValueError):
        mksetup(targets=targets)


def test_zone_epsilon_width_refused():
    with pytest.raises(ValueError):
        C.Overlay(kind="zone", timestamp=TS, price=3900.0,
                  price_end=3900.0 + 1e-9, label="z", source="s")


# ------------------------------------------------ lookahead / clocks
def test_fresh_candidate_subminute_time_not_fresh():
    idx = pd.date_range("2026-01-01T09:00:00Z", periods=8,
                        freq="15min")
    frame = pd.DataFrame({"open": 3900.0}, index=idx)
    as_of = pd.Timestamp("2026-01-01T11:00:00Z")
    assert not P._fresh_candidate(
        pd.Timestamp("2026-01-01T10:07:30Z"), frame, as_of, "M15")
    assert P._fresh_candidate(
        pd.Timestamp("2026-01-01T10:07:00Z"), frame, as_of, "M15")


def test_session_markers_forged_spec_absent():
    fake = SimpleNamespace(
        timeframe="M5",
        candles=[candle(ts="2030-01-01T07:00:00Z")])
    assert C.session_markers(fake) == []


# ------------------------------------------------ forged verdicts
@pytest.mark.parametrize("kw", [
    {"passed": "yes", "checked": 1, "failures": []},
    {"passed": True, "checked": 1, "failures": ["boom"]},
    {"passed": True, "checked": -1, "failures": []},
    {"passed": False, "checked": 1, "failures": "boom"},
])
def test_forged_qa_report_refused(kw):
    with pytest.raises(ValueError):
        C.VisualQAReport(**kw)


def test_visual_qa_incoherent_setup_fails():
    idx = pd.DatetimeIndex(["2026-01-01T09:55:00Z"])
    frame = pd.DataFrame(
        {"open": [3900.0], "high": [3902.0], "low": [3899.0],
         "close": [3900.0], "volume": [1.0]}, index=idx)
    setup = mksetup(formed_ts=idx[0])
    setup.stop = 3950.0  # stop on the profit side: incoherent
    spec = C.ChartSpec(
        timeframe="M5", as_of=TS, candles=[candle()],
        overlays=[C.Overlay(kind="entry", timestamp=idx[0],
                            price=3900.0, label="e", source="s")])
    report = C.visual_qa(SimpleNamespace(
        as_of=TS, charts={"M5": spec}, frames={"M5": frame},
        setup=setup))
    assert not report.passed


def test_render_bundle_incoherent_setup_not_claimed(tmp_path):
    bundle = SimpleNamespace(
        charts={}, symbol="XAUUSD", as_of=TS,
        setup=SimpleNamespace(
            playbook="qm_m5", setup_id="s", direction=1,
            entry=3900.0, stop=3950.0, targets=[3800.0],
            role_map=RM),
        outcome=None,
        relationships=SimpleNamespace(plain_language="x"),
        thesis=SimpleNamespace(formed="f", triggered="t",
                               confirms="c", invalidates="i"),
        feed_snapshot_id="f", strategy_version="v")
    page = C.render_bundle_page(bundle, str(tmp_path / "b.html"))
    with open(page) as fh:
        html = fh.read()
    assert "direction LONG" not in html
    assert "3950" not in html


# ------------------------------------------------ clock records
@pytest.mark.parametrize("phases", [
    {"accepted": 1, "acc\u0435pted": 1},   # homoglyph duplicate
    {"bogus": 1},
])
def test_clock_phases_vocabulary_exact(phases):
    with pytest.raises(ValueError):
        P.PlaybookResult(
            name="vol_expansion_escape", status="no_signal",
            role_map=P.role_map_for("vol_expansion_escape"),
            clocks={"H4": {"role_map": P._vol_clock_role_map("H4"),
                           "status": "no_signal", "n_candidates": 0,
                           "setup": None, "phases": phases,
                           "reason": ""}})


def test_clock_role_map_must_match_clock():
    with pytest.raises(ValueError):
        P.PlaybookResult(
            name="vol_expansion_escape", status="no_signal",
            role_map=P.role_map_for("vol_expansion_escape"),
            clocks={"H4": {"role_map": RM, "status": "no_signal",
                           "n_candidates": 0, "setup": None,
                           "phases": {}, "reason": ""}})


# ------------------------------------------------ composed
def test_composed_evaluated_record_survives_caller_mutation():
    setup = mksetup()
    result = P.PlaybookResult(
        name="qm_m5", status="evaluated", role_map=RM,
        setup=setup, n_candidates=1,
        reason=f"api_key={SECRET}")
    setup.entry, setup.stop, setup.targets = 1.0, 2.0, [0.5]
    validate_setup(result.setup)
    record = result.as_dict()
    assert record["status"] == "evaluated"
    assert record["setup"]["entry"] == 3900.0
    assert SECRET not in str(record)
