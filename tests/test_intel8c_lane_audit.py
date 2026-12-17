"""Intel8c lane audit: charts/playbooks/setup/simulate round8.

New doors past rounds 1-7: an unregistered/respelled playbook
counting as migrated or evaluated, a setup trading under a
registered name on forged clocks, a flipping candidate signal
dressing an ancient setup as fresh, lifecycle history running
backwards after the fill, fabricated outcome price/R coherence,
a bundle page claiming a fill the setup never had (and calling
a filled expiry "not filled"), incoherent chart geometry,
respelled candle offsets, a fake PosixPath redirecting the
library copy, lying QA specs/reports, and vol evaluation
fail-open on situation/phase failures.
"""
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.intelligence import charts as C
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import (
    SimulatedOutcome,
    simulate_setup,
)

TS = pd.Timestamp("2026-01-01T10:00:00Z")
RM = P.role_map_for("qm_m5")
SECRET = "sk-live-123456789"
D1_MAP = TimeframeRoleMap(
    context_tf="D1", formation_tf="D1", refinement_tf=None,
    trigger_tf="D1", entry_tf="D1", management_tf="D1",
    invalidation_tf="D1", expected_horizon="x")


def mksetup(**kw):
    base = {"setup_id": "s1", "playbook": "qm_m5",
            "playbook_version": "v1", "direction": 1,
            "entry": 3900.0, "stop": 3890.0, "targets": [3920.0],
            "role_map": RM, "formed_ts": TS}
    base.update(kw)
    return Setup(**base)


def frame(n=24, start="2026-01-01T08:00:00Z", freq="5min",
          price=3900.0):
    idx = pd.date_range(start, periods=n, freq=freq)
    return pd.DataFrame(
        {"open": price, "high": price + 2, "low": price - 1,
         "close": price, "volume": 1.0}, index=idx)


def candle(ts="2026-01-01T09:55:00Z", **kw):
    base = {"ts": ts, "open": 3900.0, "high": 3902.0,
            "low": 3899.0, "close": 3900.0, "volume": 1.0}
    base.update(kw)
    return base


# ------------------------------------------------ identity shadow
def test_unregistered_playbook_never_evaluated_or_migrated():
    with pytest.raises(ValueError):
        P.PlaybookResult(
            name="fake_pb", status="evaluated", role_map=RM,
            setup=mksetup(playbook="fake_pb"), n_candidates=1)
    fake = P.PlaybookResult(name="fake_pb", status="no_signal",
                            role_map=RM)
    record = P.migration_status({"fake_pb": fake})
    assert record["n_migrated"] == 0
    assert "fake_pb" in record["remaining"]


def test_respelled_playbook_never_migrated_twice():
    with pytest.raises(ValueError):
        P.PlaybookResult(name=" qm_m5 ", status="no_signal",
                         role_map=RM)
    forged = P.PlaybookResult(name="qm_m5", status="no_signal",
                              role_map=RM)
    forged.name = " qm_m5 "
    results = {
        "qm_m5": P.PlaybookResult(name="qm_m5", status="no_signal",
                                  role_map=RM),
        " qm_m5 ": forged,
    }
    record = P.migration_status(results)
    assert record["migrated"] == ["qm_m5"]
    assert record["n_remaining"] == 1


def test_setup_on_forged_clocks_under_registered_name_refused():
    with pytest.raises(ValueError):
        P.PlaybookResult(
            name="qm_m5", status="evaluated", role_map=RM,
            setup=mksetup(role_map=D1_MAP), n_candidates=1)
    with pytest.raises(ValueError):
        P.PlaybookResult(
            name="qm_m5", status="evaluated", role_map=D1_MAP,
            setup=mksetup(), n_candidates=1)


def test_vol_clock_shadow_map_and_top_setup_mismatch_refused():
    shadow = TimeframeRoleMap(
        context_tf="D1", formation_tf="H4", refinement_tf=None,
        trigger_tf="M1", entry_tf="M1", management_tf="H4",
        invalidation_tf="H4", expected_horizon="x")
    with pytest.raises(ValueError):
        P.PlaybookResult(
            name="vol_expansion_escape", status="no_signal",
            role_map=P.role_map_for("vol_expansion_escape"),
            clocks={"H4": {"role_map": shadow,
                           "status": "no_signal",
                           "n_candidates": 0, "setup": None,
                           "phases": {}, "reason": ""}})
    clock_role = P._vol_clock_role_map("H4")
    clock_setup = mksetup(playbook="vol_expansion_escape",
                          role_map=clock_role)
    with pytest.raises(ValueError):
        # Top setup is a different trade than the clock record.
        P.PlaybookResult(
            name="vol_expansion_escape", status="evaluated",
            role_map=P.role_map_for("vol_expansion_escape"),
            setup=mksetup(playbook="vol_expansion_escape",
                          entry=3950.0, stop=3940.0,
                          targets=[3990.0], role_map=clock_role),
            n_candidates=1,
            clocks={"H4": {"role_map": clock_role,
                           "status": "evaluated",
                           "n_candidates": 1, "setup": clock_setup,
                           "phases": {}, "reason": ""}})


def test_migration_forged_clocks_and_secret_key():
    result = P.PlaybookResult(
        name="vol_expansion_escape", status="no_signal",
        role_map=P.role_map_for("vol_expansion_escape"))
    result.clocks = {"H4": {"role_map": object(),
                            "status": "evaluated",
                            "n_candidates": 999, "setup": object(),
                            "phases": {"bogus": 1}, "reason": ""}}
    record = P.migration_status(
        {"vol_expansion_escape": result,
         f"api_key={SECRET}": object()})
    assert record["n_migrated"] == 0
    assert SECRET not in str(record)


def test_result_as_dict_terminal_setup_is_error():
    result = P.PlaybookResult(
        name="qm_m5", status="evaluated", role_map=RM,
        setup=mksetup(), n_candidates=1)
    for state in ("formed", "armed", "triggered", "candidate",
                  "approved", "order_pending", "filled",
                  "managed", "closed"):
        result.setup.transition(state, "x", TS)
    record = result.as_dict()
    assert record["status"] == "error"
    assert record["setup"] is None


def test_setup_identity_text_exact_and_secret_free():
    with pytest.raises(ValueError):
        mksetup(playbook=" qm_m5 ")
    setup = mksetup(setup_id=f"api_key={SECRET}")
    assert SECRET not in setup.setup_id
    assert SECRET not in setup.as_dict()["setup_id"]


# ------------------------------------------------ candidate forgery
def test_ancient_candidate_never_converts_to_setup():
    sig = SimpleNamespace(
        direction=1, entry_ref=3900.0, invalidation=3890.0,
        targets=[3920.0],
        timestamp=pd.Timestamp("2020-01-01T10:00:00Z"))
    cand = SimpleNamespace(
        outcome=SimpleNamespace(signal=sig), thesis="t")
    with pytest.raises(ValueError):
        P._candidate_to_setup("qm_m5", cand, frame(), TS)


def test_flipping_candidate_timestamp_not_evaluated(monkeypatch):
    calls = [0]

    class Sig:
        direction = 1
        entry_ref = 3900.0
        invalidation = 3890.0
        targets = (3920.0,)

        @property
        def timestamp(self):
            calls[0] += 1
            if calls[0] == 1:
                return pd.Timestamp("2026-01-01T09:55:00Z")
            return pd.Timestamp("2020-01-01T10:00:00Z")

    cand = SimpleNamespace(
        outcome=SimpleNamespace(signal=Sig()), thesis="t")

    class FakePB:
        def candidates(self, ctx):
            return [cand]

    spec = SimpleNamespace(
        native_tf="M5", refinement_tf="M15",
        management_horizon="x", playbook_class=FakePB)
    monkeypatch.setattr(P, "spec_for", lambda name: spec)
    result = P.evaluate_playbook("qm_m5", {"M5": frame()}, {}, TS)
    assert result.status != "evaluated"
    assert result.setup is None


def test_respelled_frame_key_is_error_not_ignored():
    result = P.evaluate_playbook(
        "qm_m5", {"M5": frame(), "m5": "junk"}, {}, TS)
    assert result.status == "error"
    with pytest.raises(ValueError):
        simulate_setup(mksetup(), TS,
                       {"M5": frame(), "m5": frame()},
                       forward=frame(0))


# ------------------------------------------------ vol fail-open
def _vol_frames():
    return {
        "H4": frame(30, start="2025-12-27T00:00:00Z", freq="4h"),
        "H1": frame(30, start="2025-12-31T04:00:00Z", freq="1h"),
        "M15": frame(30, start="2026-01-01T02:30:00Z",
                     freq="15min")}


def test_vol_situation_junk_is_error(monkeypatch):
    monkeypatch.setattr(P, "situation_from_slice",
                        lambda *a, **k: "junk")
    result = P.evaluate_playbook(
        "vol_expansion_escape", _vol_frames(), {}, TS)
    assert result.status == "error"


def test_vol_phase_failure_is_error_not_no_sequence(monkeypatch):
    def boom(frame_):
        raise RuntimeError("phase boom")

    monkeypatch.setattr(P, "_vol_sequence_phases", boom)
    result = P.evaluate_playbook(
        "vol_expansion_escape", _vol_frames(), {}, TS)
    assert result.status == "error"
    assert "no coil" not in result.reason


# ------------------------------------------------ setup history
def test_history_cannot_run_backwards_after_fill():
    setup = mksetup()
    setup.transition("formed", "x", TS)
    setup.transition("armed", "x", TS)
    setup.transition("triggered", "x", TS)
    setup.transition("candidate", "x",
                     TS + pd.Timedelta(hours=2))
    setup.transition("approved", "x", TS + pd.Timedelta(hours=2))
    setup.transition("order_pending", "x",
                     TS + pd.Timedelta(hours=2))
    setup.transition("filled", "x", TS + pd.Timedelta(hours=3))
    with pytest.raises(ValueError):
        setup.transition("managed", "x",
                         TS + pd.Timedelta(hours=1))
    assert setup.state == "filled"


def test_history_rejection_cannot_predate_formation_event():
    setup = mksetup()
    setup.transition("formed", "x", TS + pd.Timedelta(hours=5))
    with pytest.raises(ValueError):
        setup.transition("rejected", "x", TS)
    assert setup.state == "formed"


# ------------------------------------------------ simulate/outcome
@pytest.mark.parametrize("kw", [
    # Target exit at the fill price paying +500R.
    {"exit": "target", "exit_price": 3900.0, "r_net": 500.0},
    # Stop exit 3800 away paying -0.01R (implied risk absurd).
    {"exit": "stop", "exit_price": 100.0, "r_net": -0.01},
    # R is recorded to 2dp; a 6dp R is fabricated precision.
    {"exit": "target", "exit_price": 3920.0, "r_net": 1.234567},
])
def test_outcome_price_r_coherence(kw):
    with pytest.raises(ValueError):
        SimulatedOutcome(
            filled=True, fill_price=3900.0, fill_ts=TS,
            exit_ts=TS + pd.Timedelta(minutes=5), bars_held=1,
            **kw)


def test_lying_outcome_subclass_refused():
    class Lying(SimulatedOutcome):
        @property
        def filled(self):
            return True

        @filled.setter
        def filled(self, v):
            self.__dict__["filled"] = False

    with pytest.raises(ValueError):
        Lying(True, 3900.0, TS, "target", 3920.0, TS, 2.0, 0)


def test_simulate_already_executed_setup_refused():
    setup = mksetup()
    for state in ("formed", "armed", "triggered", "candidate",
                  "approved", "order_pending", "filled"):
        setup.transition(state, "x", TS)
    with pytest.raises(ValueError):
        simulate_setup(setup, TS, {"M5": frame()},
                       forward=frame(24,
                                     start="2026-01-01T10:00:00Z"))


def test_simulate_shuffled_or_junk_forward_refused():
    forward = frame(24, start="2026-01-01T10:00:00Z")
    forward.iloc[2, forward.columns.get_loc("high")] = 1.0
    with pytest.raises(ValueError):
        simulate_setup(mksetup(), TS, {"M5": frame()},
                       forward=forward.iloc[::-1])
    with pytest.raises(ValueError):
        simulate_setup(mksetup(), TS, {"M5": frame()},
                       forward=["junk"])


# ------------------------------------------------ charts geometry
def test_spec_incoherent_setup_lines_refused():
    ts = TS - pd.Timedelta(minutes=5)
    overlays = [
        C.Overlay(kind=kind, timestamp=ts, price=price,
                  label=kind, source="s")
        for kind, price in (("entry", 3900.0), ("stop", 3950.0),
                            ("target", 3960.0))]
    with pytest.raises(ValueError):
        C.ChartSpec(timeframe="M5", as_of=TS, candles=[candle()],
                    overlays=overlays, title="t")


def test_spec_zone_plus_setup_lines_refused():
    ts = TS - pd.Timedelta(minutes=5)
    overlays = [
        C.Overlay(kind="zone", timestamp=ts, price=3890.0,
                  price_end=3920.0, label="z", source="s"),
        C.Overlay(kind="entry", timestamp=ts, price=3900.0,
                  label="e", source="s")]
    with pytest.raises(ValueError):
        C.ChartSpec(timeframe="M5", as_of=TS, candles=[candle()],
                    overlays=overlays, title="t")


def test_spec_fabricated_swing_anchor_refused():
    ts = TS - pd.Timedelta(minutes=5)
    overlay = C.Overlay(kind="swing_high", timestamp=ts,
                        price=9999.0, label="SH", source="s")
    with pytest.raises(ValueError):
        C.ChartSpec(timeframe="M5", as_of=TS, candles=[candle()],
                    overlays=[overlay], title="t")


def test_candle_respelled_offset_refused():
    with pytest.raises(ValueError):
        C.ChartSpec(
            timeframe="M5", as_of=TS,
            candles=[candle(ts="2026-01-01T09:55:00+00:60")],
            title="t")


def test_symbol_padding_is_not_the_symbol():
    assert C._symbol_ok(" XAUUSD ") is None
    assert C._symbol_ok("XAUUSD") == "XAUUSD"


def test_fake_posixpath_cannot_redirect_library_copy(tmp_path):
    class PosixPath:
        def __fspath__(self):
            return str(tmp_path / "elsewhere")

    with pytest.raises(ValueError):
        C.copy_library(PosixPath())
    assert not (tmp_path / "elsewhere").exists()


def test_legend_forged_data_never_crashes():
    html = C._legend_html(
        SimpleNamespace(overlays=[]),
        {"overlays": [{"kind": "touch"}, {"kind": "zone"}],
         "sessions": [], "has_volume": True})
    assert isinstance(html, str)


# ------------------------------------------------ visual QA
def test_lying_spec_subclass_never_renders():
    fr = frame()
    candles = [{"ts": ts.isoformat(), "open": 3900.0,
                "high": 3902.0, "low": 3899.0, "close": 3900.0,
                "volume": 1.0} for ts in fr.index]

    class Lying(C.ChartSpec):
        @property
        def candles(self):
            return candles

        @candles.setter
        def candles(self, v):
            self.__dict__["candles"] = []

    spec = object.__new__(Lying)
    spec.timeframe = "M5"
    spec.as_of = TS
    spec.candles = []
    spec.overlays = []
    # QA is duck-typed over claimed fields by design; the
    # render seam is exact-type, so a lying spec can never
    # reach a page even if its claimed fields QA clean.
    with pytest.raises(ValueError):
        C._chart_data(spec, "XAUUSD")


def test_visual_qa_forged_fresh_stale_spec_fails():
    fr = frame(40, start="2025-12-01T09:00:00Z")
    candles = [{"ts": ts.isoformat(), "open": 3900.0,
                "high": 3902.0, "low": 3899.0, "close": 3900.0,
                "volume": 1.0} for ts in fr.index]
    spec = C.ChartSpec(timeframe="M5", as_of=TS, candles=candles,
                       title="t")
    assert spec.stale
    spec.stale = False  # forged fresh
    report = C.visual_qa(SimpleNamespace(
        as_of=TS, charts={"M5": spec}, frames={"M5": fr},
        setup=None))
    assert not report.passed


def test_qa_report_as_dict_forged_never_passes():
    report = C.VisualQAReport(passed=False, checked=0,
                              failures=["x"])
    report.passed = True
    report.failures = []
    record = report.as_dict()
    assert record["passed"] is False


# ------------------------------------------------ bundle outcome
def _bundle_page(tmp_path, outcome):
    bundle = SimpleNamespace(
        charts={}, symbol="XAUUSD", as_of=TS, setup=mksetup(),
        outcome=outcome,
        relationships=SimpleNamespace(plain_language="x"),
        thesis=SimpleNamespace(formed="f", triggered="t",
                               confirms="c", invalidates="i"),
        feed_snapshot_id="f", strategy_version="v")
    page = C.render_bundle_page(bundle, str(tmp_path / "b.html"))
    with open(page) as fh:
        return fh.read()


def test_bundle_fabricated_fill_not_claimed(tmp_path):
    html = _bundle_page(tmp_path, SimulatedOutcome(
        True, 3800.0, TS, "target", 3920.0,
        TS + pd.Timedelta(minutes=5), 12.0, 1))
    assert "filled at 3800.00" not in html
    assert "+12.00R" not in html


def test_bundle_outcome_r_mismatch_not_claimed(tmp_path):
    # Intel9c: a stop paying -0.01R is refused at outcome
    # construction, before any page can claim it.
    with pytest.raises(ValueError):
        SimulatedOutcome(
            True, 3900.0, TS, "stop", 3890.0,
            TS + pd.Timedelta(minutes=5), -0.01, 1)


def test_bundle_filled_expiry_not_called_not_filled(tmp_path):
    html = _bundle_page(tmp_path, SimulatedOutcome(
        True, 3900.0, TS, "expired", None,
        TS + pd.Timedelta(hours=1), None, 12))
    assert "filled at 3900.00" in html
    assert "not filled" not in html


# ------------------------------------------------ composed
def test_composed_evaluated_record_identity_survives_forgery():
    result = P.PlaybookResult(
        name="qm_m5", status="evaluated", role_map=RM,
        setup=mksetup(), n_candidates=1,
        reason=f"api_key={SECRET}")
    # Forge the record's clocks after evaluation.
    object.__setattr__(result.setup.role_map, "entry_tf", "D1")
    record = P.migration_status({"qm_m5": result})
    assert record["n_migrated"] == 0
    assert SECRET not in str(result.as_dict())
