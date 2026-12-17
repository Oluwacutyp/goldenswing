"""Charts round8 slice C: reader/study/terminal degenerate audit.

New shapes after round7: leet/homoglyph/encoded secret and
TAKE/LIVE respellings in free text, claim words dressed as the
instrument, foreign-scale bars under a gold (or suffixed-major)
label with no entry anchor, one frame aliased as another clock
(median spacing contradicts the TF label), future bars measured
as a read, incoherent ChartRead fields at a foreign scale, far
intelligence overlays, verdict vocab free text, and GOLDEN/score
dressing without the score/direction that earns it.
"""
import json
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

NOW = datetime.now(timezone.utc)
LEAK = "LEAKME12345"


def _frame(n=60, freq="1h", base=3700.0, start=None):
    if start is None:
        start = (NOW - timedelta(hours=n + 2)).replace(
            minute=0, second=0, microsecond=0)
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    step = 0.001 if base < 10 else 1.0
    pad = 0.001 if base < 10 else 5.0
    close = [base + i * step for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + pad for c in close],
         "low": [c - pad for c in close], "close": close,
         "volume": [10.0] * n}, index=idx)


# --- leet/encoded secret + claim respellings in free text ----------
def test_text_scrubs_respelled_secrets_and_claims():
    from goldenswing.charts import reader_page, study_page, tv_page
    from goldenswing.live.chart_read import ChartRead
    junk = [
        f"t0ken={LEAK}", f"passw0rd={LEAK}", f"s3cret={LEAK}",
        f"api_k3y={LEAK}", f"pwd={LEAK}", f"auth={LEAK}",
        f"token {LEAK}", f"t0ken {LEAK}",
        f"B\u0435arer {LEAK}", f"Bearer\u200b{LEAK}",
        f"token%3D{LEAK}", f"%42earer {LEAK}",
        "TAKE NOW", "T4KE", "L1VE", "\uff34\uff21\uff2b\uff25",
        "TA\u200bKE", "t a k e", "54414b45", "VEFLRQ==",
        "</script><script>alert(1)</script>",
    ]
    for s in junk:
        for out in (reader_page._text(s), tv_page._text_cap(s),
                    study_page._text(s),
                    tv_page._clean_ledger([s])[0],
                    ChartRead(tf="H1", bias_detail=s).bias_detail):
            assert LEAK not in out, (s, out)
            assert "TAKE" not in out.upper().replace(" ", ""), (s, out)
            assert "LIVE" not in out.upper().replace(" ", ""), (s, out)
            assert "<script>" not in out, (s, out)
    # Honest identifiers/labels still render.
    assert "live_scalp" in reader_page._text("live_scalp H1 swing")
    assert "hot_scalp" in tv_page._text_cap("hot_scalp entry")
    assert "swing" in study_page._text("H1 swing high")


def test_claim_word_is_not_an_instrument():
    from goldenswing.charts import reader_page, study_page, tv_page
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.intelligence.charts import _symbol_ok
    for junk in ("TAKE", "LIVE", "T4KE", "L1VE", "SECRET",
                 "TOKEN", "PASSWORD"):
        assert reader_page._symbol(junk) == "", junk
        assert study_page._symbol(junk) == "", junk
        assert tv_page._symbol(junk) == "unknown", junk
        assert _symbol_ok(junk) is None, junk
        assert f">{junk}<" not in build_terminal_page(
            instrument=junk), junk
    assert reader_page._symbol("XAUUSD.m") == "XAUUSD.m"
    assert "XAUUSD" in build_terminal_page(instrument="XAUUSD")


# --- foreign scale / aliased clock: reader -------------------------
def test_reader_foreign_scale_and_aliased_clock_absent():
    from goldenswing.charts.reader_page import build_reader_chart_model
    eur = build_reader_chart_model(
        frames={"H1": _frame(base=1.08)}, reads={},
        entry_clock="H1", symbol="XAUUSD")
    assert eur["bars"] == [] and eur["levels"] == []
    alias = build_reader_chart_model(
        frames={"M1": _frame(freq="1h")}, reads={},
        entry_clock="M1", symbol="XAUUSD")
    assert alias["bars"] == []
    honest = build_reader_chart_model(
        frames={"H1": _frame()}, reads={}, entry_clock="H1",
        symbol="XAUUSD")
    assert len(honest["bars"]) == 60
    fx = build_reader_chart_model(
        frames={"H1": _frame(base=1.08)}, reads={},
        entry_clock="H1", symbol="EURUSD.m")
    assert len(fx["bars"]) == 60


# --- tv: suffixed major + aliased clock ----------------------------
def test_tv_suffixed_major_and_aliased_clock_unavailable():
    from goldenswing.charts.signal_model import lifecycle_from_events
    from goldenswing.charts.tv_page import build_role_pages
    lc = lifecycle_from_events(
        direction=1, entry_ref=4134.5, structural_stop=4131.5,
        targets=(4136.2,), entry_zone=(4132.0, 4135.9),
        state="planned", volume=0.01)
    gold_m15 = _frame(freq="15min", base=4100.0)
    pages = build_role_pages(
        frames={"M15": gold_m15, "H1": _frame(base=4050.0)},
        lifecycle=lc, instrument="EURUSD.m", playbook="hot_scalp",
        score_line="Score 79", entry_clock="M15")
    assert "frame unavailable" in pages[0]
    hourly_as_m15 = build_role_pages(
        frames={"M15": _frame(freq="1h", base=4100.0),
                "H1": _frame(base=4050.0)},
        lifecycle=lc, instrument="XAUUSD", playbook="hot_scalp",
        score_line="Score 79", entry_clock="M15")
    assert "frame unavailable" in hourly_as_m15[0]
    honest = build_role_pages(
        frames={"M15": gold_m15, "H1": _frame(base=4050.0)},
        lifecycle=lc, instrument="XAUUSDm", playbook="hot_scalp",
        score_line="Score 79", entry_clock="M15")
    assert "chart-cfg" in honest[0]


# --- study: foreign scale, aliased panel, verdict vocab, golden ----
def test_study_scale_alias_verdict_and_golden():
    from goldenswing.charts.study_page import (
        build_chart_page,
        build_mt5_study_models,
        mt5_verdict_lines,
    )
    models = build_mt5_study_models(
        _frame(base=1.08), zone=None, entry=3700, stop=3690,
        targets=[3720], direction=1, instrument="XAUUSD")
    assert models[1]["bars"] == []
    assert "unavailable" in models[1]
    alias = build_mt5_study_models(
        _frame(freq="15min"), zone=None, entry=3755, stop=3745,
        targets=[3775], direction=1, instrument="XAUUSD")
    # M15 bars are not the H1 panel: relabelled to the proven
    # clock, never dressed as H1.
    assert alias[1]["header"]["tf"] == "M15"
    assert not alias[1]["header"]["title"].startswith("H1")
    honest = build_mt5_study_models(
        _frame(), zone=None, entry=3755, stop=3745,
        targets=[3775], direction=1, instrument="XAUUSD")
    assert honest[1]["bars"]
    lines = mt5_verdict_lines(
        direction=1, instrument="XAUUSD", playbook="hot_scalp",
        shown_score="Score 90",
        verdict={"amd_phase": f"TAKE t0ken={LEAK}",
                 "qm": {"status": "L1VE TAKE"}, "volume": {}},
        bias_d1=1, bias_h4=1, trigger="TAKE NOW", clock="H1",
        entry=3700, stop=3690, broker_stop=None, fill_price=None,
        targets=[3720])
    blob = "\n".join(lines)
    assert LEAK not in blob and "TAKE" not in blob
    assert "LIVE" not in blob and "L1VE" not in blob
    honest_lines = mt5_verdict_lines(
        direction=1, instrument="XAUUSD", playbook="hot_scalp",
        shown_score="Score 90",
        verdict={"amd_phase": "manipulation",
                 "qm": {"status": "qm_confirmed"}, "volume": {}},
        bias_d1=1, bias_h4=1, trigger="range_edge_touch",
        clock="H1", entry=3700, stop=3690, broker_stop=None,
        fill_price=None, targets=[3720])
    assert "manipulation" in "\n".join(honest_lines)
    assert "qm_confirmed" in "\n".join(honest_lines)
    # GOLDEN/score dressing: no direction / score 9999 / score 10
    # cannot print GOLDEN or an out-of-range score as fact.
    page = build_chart_page({
        "style": "signal", "bars": [], "ledger": [],
        "header": {"direction": 0, "instrument": "XAUUSD",
                   "is_golden": True, "score_value": 9999,
                   "entry": 3700, "stop": 3690,
                   "targets": [3720], "kind": "hot_scalp",
                   "timestamp": ""}})
    assert "\u2605 GOLDEN" not in page and "score 9999" not in page
    page = build_chart_page({
        "style": "signal", "bars": [], "ledger": [],
        "header": {"direction": 1, "instrument": "XAUUSD",
                   "is_golden": True, "score_value": 10,
                   "entry": 3700, "stop": 3690,
                   "targets": [3720], "kind": "hot_scalp",
                   "timestamp": ""}})
    assert "\u2605 GOLDEN" not in page
    page = build_chart_page({
        "style": "signal", "bars": [], "ledger": [],
        "header": {"direction": 1, "instrument": "XAUUSD",
                   "is_golden": True, "score_value": 85,
                   "entry": 3700, "stop": 3690,
                   "targets": [3720], "kind": "hot_scalp",
                   "timestamp": ""}})
    assert "\u2605 GOLDEN" in page and "score 85" in page


# --- chart_read: alias, future, incoherent scale -------------------
def test_chart_read_alias_future_and_incoherent():
    from goldenswing.live.chart_read import ChartRead, read_chart
    assert read_chart(_frame(), tf="H1") is not None
    future = _frame(start=NOW + timedelta(days=30))
    assert read_chart(future, tf="H1") is None
    read = ChartRead(
        tf="H1", bias=1, phase="trend",
        swings_high=[(1, 100.0), (2, 101.0), (2, 9999.0)],
        swings_low=[(1, 3700.0), (2, 3701.0)],
        poc=1.08, vah=2.0, val=1.0, ote_band=(1.0, 2.0),
        fib_levels=[(0.5, 1.08)],
        zones=[{"kind": "support", "level": 3700.0,
                "top": 3710.0, "bottom": 3690.0, "index": 3},
               {"kind": "resistance", "level": 3700.0,
                "top": 3710.0, "bottom": 3690.0, "index": 3}],
        bars_count=40,
        last_bar_time=(NOW + timedelta(hours=47)).isoformat())
    out = read.to_dict()
    assert out["swings_high"] == [] and out["swings_low"] == []
    assert out["poc"] is None and out["ote_band"] is None
    assert out["fib_levels"] == [] and out["zones"] == []
    assert out["last_bar_time"] is None


# --- intelligence: far overlay + foreign scale ---------------------
def test_intelligence_far_overlay_and_foreign_scale():
    from goldenswing.intelligence.charts import ChartSpec, Overlay, _chart_data
    now = pd.Timestamp.now(tz="UTC").floor("h")
    candles = []
    for i in range(30):
        ts = now - pd.Timedelta(hours=30 - i)
        c = 3700.0 + i
        candles.append({"ts": ts.isoformat(), "open": c,
                        "high": c + 5, "low": c - 5, "close": c,
                        "volume": 1.0})
    with pytest.raises(ValueError):
        ChartSpec(
            timeframe="H1", as_of=now, candles=candles,
            overlays=[Overlay(
                kind="entry",
                timestamp=now - pd.Timedelta(hours=1), price=1.08,
                label="entry", source="reader")],
            title="XAUUSD H1")
    spec = ChartSpec(timeframe="H1", as_of=now, candles=candles,
                     overlays=[], title="H1")
    with pytest.raises(ValueError):
        _chart_data(spec, "EURUSD.m")  # gold candles, FX label
    assert _chart_data(spec, "XAUUSD")["candles"]
    ov = Overlay(kind="annotation",
                 timestamp=now - pd.Timedelta(hours=1),
                 price=3700.0,
                 label=f"note T4KE t0ken={LEAK}", source="reader")
    assert LEAK not in ov.label and "T4KE" not in ov.label


# --- composed: forged frames -> no live/gold/secret claim ----------
def test_composed_forged_inputs_no_claim(tmp_path):
    from goldenswing.charts.reader_page import (
        build_reader_chart_model,
        build_reader_chart_page,
    )
    model = build_reader_chart_model(
        frames={"M1": _frame(freq="1h", base=1.08)}, reads={},
        entry_clock="M1", symbol="XAUUSD", direction=1,
        entry=3700, stop=3690, targets=[3720],
        playbook=f"T4KE t0ken={LEAK}",
        confluence_note=f"L1VE token {LEAK}",
        reader_model={"available": True,
                      "verdict_line": f"TAKE LIVE t0ken={LEAK}",
                      "rows": []})
    assert model["bars"] == [] and model["levels"] == []
    blob = json.dumps(model)
    assert LEAK not in blob and "T4KE" not in blob
    assert "L1VE" not in blob
    out = build_reader_chart_page(model, path=tmp_path / "r.html")
    assert out is not None
    page = (tmp_path / "r.html").read_text()
    assert LEAK not in page
    # The JS bundle itself may contain the substring; the model
    # JSON claim must not.
    model_json = page.split("__READER_MODEL = ", 1)[1]
    assert "TAKE" not in model_json and "LIVE" not in model_json
