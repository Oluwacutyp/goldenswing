"""Gap-sweep lane: FVG gap-through, forecast Wilder ATR, reader
surfaces, journal log_note integrity."""
import numpy as np
import pandas as pd


def _tracker_with_bullish():
    from goldenswing.v2_confluence.fvg import FVGTracker
    t = FVGTracker()
    # bullish FVG: low[2]=105 > high[0]=100 -> zone [100,105]
    t.on_bar(100.0, 99.0, 0)
    t.on_bar(104.0, 100.5, 1)
    t.on_bar(106.0, 105.0, 2)
    assert len(t.zones) == 1 and t.zones[0].status == "ACTIVE"
    return t


def test_fvg_bar_gapping_through_bullish_zone_fills_it():
    t = _tracker_with_bullish()
    t.on_bar(98.0, 97.0, 3)  # entirely below bottom=100: gap-through
    z = t.zones[0]
    assert z.status == "FILLED"
    assert z.mitigated_idx == 3
    assert z not in t.active()


def test_fvg_bar_gapping_through_bearish_zone_fills_it():
    from goldenswing.v2_confluence.fvg import FVGTracker
    t = FVGTracker()
    # bearish FVG: high[2]=95 < low[0]=100 -> zone [95,100]
    t.on_bar(101.0, 100.0, 0)
    t.on_bar(99.5, 96.0, 1)
    t.on_bar(95.0, 94.0, 2)
    assert len(t.zones) == 1 and t.zones[0].direction == -1
    t.on_bar(103.0, 102.0, 3)  # entirely above top=100
    assert t.zones[0].status == "FILLED"
    assert t.zones[0].mitigated_idx == 3
    assert t.zones[0] not in t.active()


def test_fvg_gap_through_clears_suspect():
    t = _tracker_with_bullish()
    t.zones[0].suspect = True
    t.on_bar(98.0, 97.0, 3)
    assert t.zones[0].suspect is False
    assert t.zones[0].status == "FILLED"


def test_fvg_overlap_still_mitigates_not_fills():
    t = _tracker_with_bullish()
    t.on_bar(104.0, 102.0, 3)  # trades into zone, low above bottom
    assert t.zones[0].status == "MITIGATED"


def test_forecast_atr_is_canonical_wilder():
    from goldenswing.forecast.mtf import FEATURE_SET, _atr
    from goldenswing.live.atr import atr_series
    rng = np.random.default_rng(7)
    close = 3700 + np.cumsum(rng.normal(0, 3, 80))
    df = pd.DataFrame({"high": close + 2, "low": close - 2,
                       "close": close})
    got = _atr(df).to_numpy(dtype=float)
    want = atr_series(df["high"], df["low"], df["close"], 14)
    assert np.isnan(got[:13]).all()  # warmup stays unmeasured
    np.testing.assert_allclose(got[13:], want[13:], rtol=1e-12)
    # feature distribution changed -> old bundles must be refused
    assert FEATURE_SET == "mtf-v3"


def test_log_note_context_cannot_override_type_or_text(tmp_path):
    from goldenswing.execution.learning import TradeJournal
    j = TradeJournal(tmp_path / "j.jsonl")
    rec = j.log_note("real note", type="open",
                     playbook="x")
    assert rec["type"] == "note"
    assert rec["text"] == "real note"
    assert rec["playbook"] == "x"
    assert j.records()[0]["type"] == "note"


def _frames(n=120):
    idx = pd.date_range("2026-12-01", periods=n, freq="h", tz="UTC")
    close = np.linspace(3700, 3760, n)
    df = pd.DataFrame({"open": close, "high": close + 2,
                       "low": close - 2, "close": close,
                       "volume": np.ones(n)}, index=idx)
    return {"H1": df, "H4": df, "D1": df, "M15": df, "M30": df,
            "M5": df}


def test_signal_web_model_and_page_carry_reader_state():
    from goldenswing.charts.signal_web import (
        build_signal_web_model,
        build_signal_web_page,
    )
    model = build_signal_web_model(frames=_frames(), candidates=[])
    # Merged contract: model["reader"] is the reader_surface
    # evidence model (None until the caller measures it); the
    # standing TFReader state rides as model["reader_line"].
    assert model["reader"] is None
    line = model["reader_line"]
    assert line and "reader" in line.lower()
    page = build_signal_web_page(model)
    assert "Reader" in page
    assert line.split("·")[0].strip() in page


def test_status_hub_shows_reader_line_when_runner_provides_it():
    # the hub builder must consult a guarded reader_line on the
    # control, like setup_line/health_line
    import inspect

    from goldenswing.execution import mt5_commands
    src = inspect.getsource(mt5_commands._mt5_status)
    assert "reader_line" in src


def test_runner_reader_line_honest_when_no_stack(tmp_path):
    # Constructing the full runner is heavy; the method contract is
    # exercised via a minimal stand-in bound to the real function.
    import types

    from goldenswing.execution.mt5_runner import MT5Runner
    fake = types.SimpleNamespace(
        cfg=types.SimpleNamespace(reader_enabled=True),
        _stack=None, _tf_reader=None,
        _ensure_reader=lambda: None)
    line = MT5Runner.reader_line(fake)
    assert "reader" in line.lower()
    assert "no" in line.lower()  # honest unavailable, never invented
