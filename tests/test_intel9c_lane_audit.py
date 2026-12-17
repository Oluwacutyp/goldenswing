"""Intel9c lane audit: charts/playbooks/setup/simulate round9.

New doors past rounds 1-8: an already-filled/managed setup
counting as an evaluated candidate (and migrated), homoglyph /
markdown identity text, secret history reasons validating,
epsilon-priced setups, stop outcomes paying ~0R, bars_held
beyond the finest clock's span, sub-minute/ancient outcome
stamps, secret/markdown result name/thesis/reason, off-grid
candidate bars, aliased candidates counted as many, vol clock
counts incoherent with the top record, markdown/double-encoded/
ANSI-bracket claim injection in chart text, epsilon setup
lines and epsilon-duplicate swings, QA forged-fresh via falsy
non-bool stale, a bundle page claiming a future fill/exit, and
build_chart_spec crashing on zone+lines instead of absenting
the second geometry.  Honest controls still pass/render.
"""
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.intelligence import charts as C
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence.setup import Setup, validate_setup
from goldenswing.intelligence.simulate import (
    SimulatedOutcome,
    simulate_setup,
)
from goldenswing.intelligence.timeframe import TimeframeState

TS = pd.Timestamp("2026-01-01T10:00:00Z")
RM = P.role_map_for("qm_m5")
SECRET = "supersecretvalue123"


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


def walked(state):
    setup = mksetup()
    for st in ("formed", "armed", "triggered", "candidate",
               "approved", "order_pending", "filled", "managed"):
        setup.transition(st, "x", TS)
        if st == state:
            return setup
    raise AssertionError(state)


# ------------------------------------------------ identity / setup
@pytest.mark.parametrize("state", ["filled", "managed"])
def test_executed_setup_never_evaluated_or_migrated(state):
    with pytest.raises(ValueError):
        P.PlaybookResult(name="qm_m5", status="evaluated",
                         role_map=RM, setup=walked(state),
                         n_candidates=1)
    result = P.PlaybookResult(name="qm_m5", status="evaluated",
                              role_map=RM, setup=mksetup(),
                              n_candidates=1)
    result.setup = walked(state)  # forged past construction
    record = P.migration_status({"qm_m5": result})
    assert record["n_migrated"] == 0
    assert result.as_dict()["status"] == "error"


def test_homoglyph_and_markdown_identity_refused():
    with pytest.raises(ValueError):
        mksetup(playbook="qм_m5")  # Cyrillic м
    with pytest.raises(ValueError):
        mksetup(setup_id="[TAKE](https://evil.example)")
    with pytest.raises(ValueError):
        mksetup(history=[{"state": "observed",
                          "ts": TS.isoformat(),
                          "reason": "[x](javascript:alert(1))"}])
    setup = mksetup()
    with pytest.raises(ValueError):
        setup.transition("formed", "[x](https://evil.example)", TS)
    assert setup.state == "observed"


def test_forged_secret_history_reason_never_validates():
    setup = mksetup()
    setup.history[0]["reason"] = f"api_key={SECRET}"
    with pytest.raises(ValueError):
        validate_setup(setup)


def test_epsilon_priced_setup_refused():
    with pytest.raises(ValueError):
        mksetup(entry=1e-9, stop=5e-10, targets=[2e-9])


@pytest.mark.parametrize("formed", ["1999-01-01T10:00:00Z",
                                    "2101-01-01T10:00:00Z"])
def test_setup_formed_outside_clock_band_refused(formed):
    with pytest.raises(ValueError):
        mksetup(formed_ts=pd.Timestamp(formed))


# ------------------------------------------------ fabricated outcome
@pytest.mark.parametrize("kw", [
    # Stop exit at the fill paying 0R; stop paying -0.01R.
    {"exit": "stop", "exit_price": 3900.0, "exit_ts": TS,
     "r_net": 0.0, "bars_held": 0},
    {"exit": "stop", "exit_price": 3899.0,
     "exit_ts": TS + pd.Timedelta(minutes=5), "r_net": -0.01,
     "bars_held": 1},
    {"exit": "invalidated", "exit_price": 3895.0,
     "exit_ts": TS + pd.Timedelta(minutes=5), "r_net": -0.5,
     "bars_held": 1},
    # Target exit at the fill is not a target.
    {"exit": "target", "exit_price": 3900.0, "exit_ts": TS,
     "r_net": 0.0, "bars_held": 0},
    # Held bars beyond the finest (M1) clock's span.
    {"exit": "target", "exit_price": 3920.0,
     "exit_ts": TS + pd.Timedelta(minutes=1), "r_net": 2.0,
     "bars_held": 100000},
])
def test_fabricated_outcome_geometry_refused(kw):
    with pytest.raises(ValueError):
        SimulatedOutcome(filled=True, fill_price=3900.0,
                         fill_ts=TS, **kw)


@pytest.mark.parametrize("fill_ts", [
    TS + pd.Timedelta(milliseconds=500),
    pd.Timestamp("1999-01-01T10:00:00Z"),
    pd.Timestamp("2101-01-01T10:00:00Z"),
])
def test_outcome_stamp_off_clock_band_refused(fill_ts):
    with pytest.raises(ValueError):
        SimulatedOutcome(
            filled=True, fill_price=3900.0, fill_ts=fill_ts,
            exit="target", exit_price=3920.0,
            exit_ts=fill_ts + pd.Timedelta(minutes=5),
            r_net=2.0, bars_held=1)


def test_negative_zero_r_normalized():
    out = SimulatedOutcome(
        filled=True, fill_price=3900.0, fill_ts=TS,
        exit="target", exit_price=3900.01,
        exit_ts=TS + pd.Timedelta(minutes=5), r_net=-0.0,
        bars_held=1)
    assert str(out.r_net) == "0.0"


# ------------------------------------------------ playbook records
def test_result_name_thesis_reason_injection_neutralized():
    result = P.PlaybookResult(
        name=f"api_key={SECRET}", status="no_signal", role_map=RM,
        thesis="[TAKE](https://evil.example)",
        reason="[x](javascript:alert(1))")
    assert SECRET not in result.name
    assert "evil.example" not in result.thesis
    assert "javascript:" not in result.reason
    assert SECRET not in str(result.as_dict())
    with pytest.raises(ValueError):
        P.PlaybookResult(name="qм_m5", status="no_signal",
                         role_map=RM)


def test_subminute_candidate_never_converts():
    sig = SimpleNamespace(
        direction=1, entry_ref=3900.0, invalidation=3890.0,
        targets=[3920.0],
        timestamp=pd.Timestamp("2026-01-01T09:03:30Z"))
    cand = SimpleNamespace(
        outcome=SimpleNamespace(signal=sig), thesis="t")
    with pytest.raises(ValueError):
        P._candidate_to_setup("qm_m5", cand, frame(), TS)


def test_aliased_candidates_counted_once(monkeypatch):
    sig = SimpleNamespace(
        direction=1, entry_ref=3900.0, invalidation=3890.0,
        targets=[3920.0],
        timestamp=pd.Timestamp("2026-01-01T09:55:00Z"))
    cand = SimpleNamespace(
        outcome=SimpleNamespace(signal=sig), thesis="t")
    twin = SimpleNamespace(
        outcome=SimpleNamespace(signal=SimpleNamespace(
            direction=1, entry_ref=3900.0, invalidation=3890.0,
            targets=[3920.0],
            timestamp=pd.Timestamp("2026-01-01T09:55:00Z"))),
        thesis="t")

    class FakePB:
        def candidates(self, ctx):
            return [cand] * 50 + [twin] * 50

    spec = SimpleNamespace(
        native_tf="M5", refinement_tf="M15",
        management_horizon="x", playbook_class=FakePB)
    monkeypatch.setattr(P, "spec_for", lambda name: spec)
    result = P.evaluate_playbook("qm_m5", {"M5": frame()}, {}, TS)
    assert result.status == "evaluated"
    assert result.n_candidates == 1


def test_vol_clock_counts_cohere_with_top_record():
    clock_rm = P._vol_clock_role_map("H4")
    clock_setup = mksetup(playbook="vol_expansion_escape",
                          role_map=clock_rm)
    clocks = {"H4": {"role_map": clock_rm, "status": "evaluated",
                     "n_candidates": 1, "setup": clock_setup,
                     "phases": {}, "reason": ""}}
    with pytest.raises(ValueError):
        # Top count fabricated far beyond its clock records.
        P.PlaybookResult(
            name="vol_expansion_escape", status="evaluated",
            role_map=P.role_map_for("vol_expansion_escape"),
            setup=clock_setup, n_candidates=999999, clocks=clocks)
    with pytest.raises(ValueError):
        # An evaluated clock under a no_signal top is two truths.
        P.PlaybookResult(
            name="vol_expansion_escape", status="no_signal",
            role_map=P.role_map_for("vol_expansion_escape"),
            clocks=clocks)


# ------------------------------------------------ charts
@pytest.mark.parametrize("label", [
    "[TAKE](https://evil.example)",
    "%2554%2541%254B%2545",          # double-encoded TAKE
    "[31mTAKE[0m",                   # ANSI bracket dressing
    "![x](https://evil.example/i.png)",
])
def test_overlay_label_injection_scrubbed(label):
    overlay = C.Overlay("annotation", TS, 3900.0, label, "src")
    assert "TAKE" not in overlay.label
    assert "evil.example" not in overlay.label
    assert "[31m" not in overlay.label


def test_spec_title_provenance_markdown_scrubbed():
    spec = C.ChartSpec(
        "M5", TS, candles=[],
        title="[x](javascript:alert(1))",
        provenance="see [y](https://evil.example)")
    assert "javascript:" not in spec.title
    assert "evil.example" not in spec.provenance


def test_qa_failure_text_scrubbed():
    report = C.VisualQAReport(
        False, 1, ["TAKE guaranteed [x](javascript:alert(1))"])
    assert "TAKE" not in report.failures[0]
    assert "javascript:" not in report.failures[0]


def test_spec_epsilon_setup_line_refused():
    overlays = [
        C.Overlay("entry", TS, 3900.0, "e", "s"),
        C.Overlay("stop", TS, 3899.999999, "s", "s"),
        C.Overlay("target", TS, 3920.0, "t", "s")]
    with pytest.raises(ValueError):
        C.ChartSpec("M5", TS, candles=[candle()], overlays=overlays)


def test_spec_epsilon_duplicate_swing_refused():
    at = TS - pd.Timedelta(minutes=5)
    overlays = [
        C.Overlay("swing_high", at, 3902.0, "a", "s"),
        C.Overlay("swing_high", at, 3901.995, "b", "s")]
    with pytest.raises(ValueError):
        C.ChartSpec("M5", TS, candles=[candle()], overlays=overlays)


@pytest.mark.parametrize("stale", [0, "false", None])
def test_visual_qa_falsy_stale_claim_fails(stale):
    old = candle("2025-01-01T09:55:00Z")
    idx = pd.date_range("2025-01-01T09:55:00Z", periods=1,
                        freq="5min")
    canonical = pd.DataFrame(
        {"open": 3900.0, "high": 3902.0, "low": 3899.0,
         "close": 3900.0, "volume": 1.0}, index=idx)
    bundle = SimpleNamespace(
        as_of=TS,
        charts={"M5": SimpleNamespace(
            timeframe="M5", as_of=TS, candles=[old], overlays=[],
            stale=stale)},
        frames={"M5": canonical}, setup=None)
    report = C.visual_qa(bundle)
    assert not report.passed
    assert any("stale" in f for f in report.failures)


def _bundle_page(tmp_path, outcome, as_of=TS):
    bundle = SimpleNamespace(
        charts={}, symbol="XAUUSD", as_of=as_of, setup=mksetup(),
        outcome=outcome,
        thesis=SimpleNamespace(formed="f", triggered="t",
                               confirms="c", invalidates="i"),
        relationships=SimpleNamespace(plain_language="r"),
        feed_snapshot_id="feed", strategy_version="v")
    path = C.render_bundle_page(bundle, str(tmp_path / "p.html"))
    return open(path).read()


def test_bundle_future_fill_or_exit_not_claimed(tmp_path):
    future_exit = SimulatedOutcome(
        True, 3900.0, TS, "target", 3920.0,
        TS + pd.Timedelta(days=30), 2.0, 10)
    assert "not recorded" in _bundle_page(tmp_path, future_exit)
    future_fill = SimulatedOutcome(
        True, 3900.0, TS + pd.Timedelta(days=30), "expired",
        None, TS + pd.Timedelta(days=31), None, 10)
    assert "not recorded" in _bundle_page(tmp_path, future_fill)


def test_bundle_bars_held_off_entry_clock_not_claimed(tmp_path):
    # 5-minute span on an M5 entry clock held at most 1 bar.
    outcome = SimulatedOutcome(
        True, 3900.0, TS, "target", 3920.0,
        TS + pd.Timedelta(minutes=5), 2.0, 5)
    assert "not recorded" in _bundle_page(tmp_path, outcome)


def test_build_spec_zone_plus_lines_absent_not_crash():
    state = TimeframeState(
        symbol="XAUUSD", timeframe="M5", as_of=TS,
        last_close_ts=TS - pd.Timedelta(minutes=5),
        last_close=3900.0, structure="range", regime="range",
        atr=1.0, n_bars=24)
    overlays = [
        C.Overlay("zone", TS - pd.Timedelta(minutes=5), 3890.0,
                   "zone", "s", price_end=3920.0),
        C.Overlay("entry", TS - pd.Timedelta(minutes=5), 3900.0,
                  "e", "s")]
    spec = C.build_chart_spec("XAUUSD", "M5", TS, frame(), state,
                              overlays=overlays)
    kinds = {o.kind for o in spec.overlays}
    assert not ("zone" in kinds and "entry" in kinds)


def test_symbol_case_respell_canonicalized():
    spec = C.ChartSpec("M5", TS, candles=[candle()],
                       title="XAUUSD M5")
    data = C._chart_data(spec, "xauusd")
    assert data["symbol"] == "XAUUSD"


# ------------------------------------------------ composed + honest
def test_composed_forged_candidate_never_evaluated(monkeypatch):
    sig = SimpleNamespace(
        direction=1, entry_ref=3900.0, invalidation=3920.0,
        targets=[3890.0],  # same-side geometry
        timestamp=pd.Timestamp("2026-01-01T09:03:00Z"))
    cand = SimpleNamespace(
        outcome=SimpleNamespace(signal=sig),
        thesis="[TAKE](https://evil.example)")

    class FakePB:
        def candidates(self, ctx):
            return [cand] * 20

    spec = SimpleNamespace(
        native_tf="M5", refinement_tf="M15",
        management_horizon="x", playbook_class=FakePB)
    monkeypatch.setattr(P, "spec_for", lambda name: spec)
    result = P.evaluate_playbook("qm_m5", {"M5": frame()}, {}, TS)
    assert result.status != "evaluated"
    assert result.setup is None
    assert "evil.example" not in str(result.as_dict())


def test_honest_controls_still_pass(tmp_path):
    setup = mksetup()
    result = P.PlaybookResult(name="qm_m5", status="evaluated",
                              role_map=RM, setup=setup,
                              n_candidates=1, thesis="range break")
    assert result.as_dict()["status"] == "evaluated"
    out = simulate_setup(
        mksetup(formed_ts=TS - pd.Timedelta(minutes=30)), TS,
        {"M5": frame()}, forward=frame(
            6, start="2026-01-01T10:00:00Z"))
    assert out.exit in ("target", "stop", "expired")
    outcome = SimulatedOutcome(
        True, 3900.0, TS, "target",
        3920.0, TS + pd.Timedelta(minutes=5), 2.0, 1)
    page = _bundle_page(tmp_path, outcome)
    assert "+2.00R" in page
    overlay = C.Overlay("annotation", TS, 3900.0,
                        "M5 swing high 3902.00", "reader")
    assert overlay.label == "M5 swing high 3902.00"
