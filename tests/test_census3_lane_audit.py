"""Census/validity degenerate round 3 audit."""
import numpy as np
import pandas as pd

from goldenswing.execution import validity as V
from goldenswing.live import census_evidence as ce
from goldenswing.live import patterns as P
from goldenswing.live.candle_taxonomy import detect_named_patterns


def _frame(n=80):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    s = np.sin(np.arange(n) / 5.0)
    return pd.DataFrame(
        {"open": 100 + s, "high": 101 + s, "low": 99 + s,
         "close": 100.5 + s}, index=idx)


def test_num_huge_int_absent_not_crash():
    assert ce._num(10 ** 400) is None
    assert ce._num(1 + 2j) is None
    assert ce._exact_int(1e308) is None


def test_string_and_complex_prices_not_recorded():
    assert ce.census_snapshot(
        frame=_frame().astype(str), tf="M15")["status"] \
        == "unavailable"
    f = _frame()
    f["close"] = f["close"].astype(complex)
    assert ce.census_snapshot(frame=f, tf="M15")["status"] \
        == "unavailable"
    assert detect_named_patterns(_frame().astype(str)) == []


def test_impossible_bar_never_fabricates_premium():
    f = _frame()
    f.iloc[-1] = [100.0, 101.0, 99.0, 500.0]
    snap = ce.census_snapshot(frame=f, tf="M15")
    pd_read = snap["premium_discount"]
    assert pd_read["status"] == "recorded"
    assert pd_read["range_high"] < 200
    assert pd_read["ote_high"] < 200
    assert P.premium_discount(f)["eq"] is None


def test_premium_discount_nan_close_absent():
    f = _frame()
    f.iloc[-1, f.columns.get_loc("close")] = np.nan
    out = P.premium_discount(f)
    assert out["eq"] is None
    assert "allowed_direction" not in out


def test_lookback_junk_fail_closed():
    assert P.premium_discount(_frame(), lookback=-5)["eq"] is None
    assert P.premium_discount(_frame(), lookback="120")["eq"] is None
    assert P.breaker_blocks(_frame(), lookback="60") == []
    assert P.mitigation_blocks(_frame(), lookback=True) == []
    assert detect_named_patterns(_frame(), window="10") == []
    assert detect_named_patterns(_frame(), window=True) == []


def test_taxonomy_hit_fields_sanitized(monkeypatch):
    monkeypatch.setattr(
        ce, "detect_named_patterns",
        lambda frame, window=10: [{
            "name": "hammer", "direction": 1, "bar_index": 78,
            "bar_ts": "t", "bars_ago": 1,
            "evil": float("inf"), "obj": object()}])
    out = ce._taxonomy(_frame())
    # census5a: bar_ts is derived from the frame, never the
    # producer row's stamp.
    assert out == [{"name": "hammer", "direction": 1,
                    "bar_index": 78,
                    "bar_ts": str(_frame().index[78]),
                    "bars_ago": 1}]


def test_generator_evidence_not_silently_dropped():
    verdict = V.rejudge(
        V.ValidityState(),
        (e for e in [V.Evidence("invalidation_breach", -1.0,
                                force=-4.0)]),
        V.EvidenceWeights())
    assert not verdict.alive
    weights = V.EvidenceWeights()
    deltas = weights.learn(
        (e for e in [V.Evidence("structure", 1.0)]),
        conviction=0.5, outcome_valid=True)
    assert deltas and weights.outcomes == 1
    ctx = {"direction": 1,
           "extra": (e for e in [V.Evidence("x", 1.0)])}
    assert [e.name for e in V.gather_evidence(ctx)] == ["x"]


def test_verdict_nan_conviction_not_alive():
    verdict = V.Verdict(float("nan"), True, [], [], "")
    assert verdict.conviction == 0.0
    assert verdict.alive is False
    assert "nan" not in verdict.kill_detail()


def test_weights_roundtrip_str_keys_only():
    weights = V.EvidenceWeights(weights={"structure": 2.0, 1: 3.0})
    out = weights.to_dict()
    assert out["weights"] == {"structure": 2.0}
    assert V.EvidenceWeights.from_dict(out).weight("structure") == 2.0


def test_huge_counts_saturate_not_absent():
    # Geo12c deliberate gate (b79c stale half): a huge
    # count is dissent at the cap, never absent evidence —
    # abstaining let 10**400 touches argue nothing.
    ctx = {"direction": 1, "touches": 10 ** 400,
           "bars_in_zone": 10 ** 400, "age_bars": 10 ** 400}
    by_name = {e.name: e for e in V.gather_evidence(ctx)}
    assert by_name["zone_consumption"].value == -0.9
    assert by_name["absorption"].value == -0.9
    assert by_name["age"].value == 0.0
    # Saturated at the cap in the journaled detail too —
    # the raw 10**400 never rides the record.
    assert all("1000000000" in e.detail
               for e in by_name.values())
    # Junk counts still abstain; honest counts still read.
    junk = [e.name for e in V.gather_evidence(
        {"direction": 1, "touches": -1,
         "bars_in_zone": "x", "age_bars": True})]
    assert "zone_consumption" not in junk
    assert "absorption" not in junk
    assert "age" not in junk
    honest = {e.name: e.value for e in V.gather_evidence(
        {"direction": 1, "touches": 0, "bars_in_zone": 1,
         "age_bars": 1})}
    assert honest["zone_consumption"] == 0.0
    assert honest["absorption"] < 0
