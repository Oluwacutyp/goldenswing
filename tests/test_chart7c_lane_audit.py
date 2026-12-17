"""Charts round7 slice C: reader/study/terminal degenerate audit.

Remaining shapes after round6: free-text instrument/timeframe
forgeries, respelled duplicate levels/studies, conflicting
duplicate bars (last-wins), ancient/huge prices, secret-shaped
keys/values in bounded payloads and PNG text chunks, incoherent
study/read geometry rendered as signal, forged QA pass, and a
reader JS model that drew future/conflicting bars.
"""
import json
import pathlib
import struct
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

NOW = datetime.now(timezone.utc)
FUTURE = (NOW + timedelta(days=365)).isoformat()
LEAK = "LEAKME12345"


def _frame(n=40):
    idx = pd.date_range("2026-12-01", periods=n, freq="1h", tz="UTC")
    close = [3700.0 + i for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [10.0] * n}, index=idx)


# --- terminal instrument is a symbol, not free text ----------------
def test_terminal_instrument_canonical_symbol_only():
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_instrument
    for junk in ("TAKE NOW", "XAUUSD TAKE", "EUR USD",
                 "password hunter2value", "XАUUSD"):
        assert junk not in build_terminal_page(instrument=junk), junk
        assert _clean_instrument(junk) == "", junk
    assert "XAUUSD" in build_terminal_page(instrument="ＸＡＵＵＳＤ")
    assert _clean_instrument("XAUUSD.m") == "XAUUSD.m"


# --- tv_page: secret text, price cap, duplicate titles -------------
def test_tv_text_redacts_and_cfg_caps_and_dedupes():
    from goldenswing.charts import tv_page
    assert LEAK not in tv_page._text_cap(f"label Bearer {LEAK}")
    assert LEAK not in tv_page._clean_ledger([f"token={LEAK}"])[0]
    assert LEAK not in tv_page._html_escape(f"Bearer {LEAK}")
    cfg = tv_page._clean_cfg({
        "lines": [{"price": 1e14, "title": "huge"},
                  {"price": 3700, "title": "entry"},
                  {"price": 9999, "title": "Entry"}],
        "bands": [{"top": 1e14, "bottom": 3700}],
        "markers": [{"time": 1700000000, "text": "entry",
                     "position": "belowBar", "shape": "arrowUp"},
                    {"time": 1700000000, "text": "entry",
                     "position": "belowBar", "shape": "arrowUp"}],
        "header": {"role": f"Bearer {LEAK}", "fresh": f"token={LEAK}"},
        "ledger": [f"Bearer {LEAK}"]})
    assert [ln["price"] for ln in cfg["lines"]] == [3700.0]
    assert cfg["bands"] == [] and len(cfg["markers"]) == 1
    assert LEAK not in json.dumps(cfg)


def test_tv_studies_dedupe_and_no_none_times():
    from goldenswing.charts import tv_page
    frame = _frame()
    spec = NS(kind="bollinger", clock_tf="H1",
              label=f"Bearer {LEAK}", pane="main", params={})
    aux, _lines, _sub, ledger, _extra = tv_page._studies_cfg(
        [spec, spec], frame, frame, [None] * len(frame),
        {"H1": frame})
    assert aux == []  # no drawable times: no None-time points
    assert len(ledger) == 1 and LEAK not in ledger[0]


def test_tv_bars_conflicting_duplicate_and_ancient_poisoned():
    from goldenswing.charts import tv_page
    idx = pd.to_datetime(["1970-01-01T00:00Z",
                          "2026-12-01T00:00Z", "2026-12-01T00:00Z",
                          "2026-12-01T01:00Z"])
    frame = pd.DataFrame(
        {"open": [1, 3700, 100, 3701], "high": [2, 3710, 101, 3711],
         "low": [0.5, 3690, 99, 3691],
         "close": [1.5, 3705, 100.5, 3706]}, index=idx)
    bars = tv_page._bars_json(frame)
    assert [b["time"] for b in bars] == [
        int(pd.Timestamp("2026-12-01T01:00Z").timestamp())]


# --- studies: trend geometry names/prices, ema order ----------------
def test_studies_trend_geometry_and_ema_order():
    from goldenswing.charts.studies import study_series
    frame = _frame()
    out = study_series(frame, "trend_geometry", {"levels": {
        f"Bearer {LEAK}": 3700, "origin": 3700, "Origin": 9999,
            "huge": 1e14,
        "extreme": 3800}})
    assert out is not None
    assert set(out) == {"origin", "extreme"}
    assert study_series(frame, "ema_pair",
                        {"fast": 21, "slow": 9}) is None
    honest = study_series(frame, "ema_pair", {"fast": 9, "slow": 21})
    assert honest["fast"][-1] > honest["slow"][-1]


# --- chart_read cross-field coherence -------------------------------
def test_chart_read_incoherent_fields_absent():
    from goldenswing.live.chart_read import ChartRead
    read = ChartRead(
        tf="H1", bias=1, phase="trend", ote_band=(3700, 3700),
        poc=3700, vah=3800, val=None,
        displacement="strong", displacement_direction=0,
        acceptance="accepted", acceptance_direction=0,
        acceptance_closes=2,
        fib_levels=[(0.5, 3700)], bars_count=0)
    assert read.ote_band is None
    assert read.poc == 3700 and read.vah is None
    assert read.displacement == "absent"
    assert read.acceptance == "absent"
    honest = ChartRead(
        tf="H1", bias=1, phase="trend", ote_band=(3680, 3650),
        fib_range=(3800, 3600),
        poc=3700, vah=3800, val=3600, bars_count=40,
        displacement="strong", displacement_direction=1,
        acceptance="accepted", acceptance_direction=1,
        acceptance_closes=2)
    assert honest.ote_band == (3680.0, 3650.0)
    assert honest.displacement == "strong"


# --- reader: fake clock, row vocab, respelled duplicate levels -----
def test_reader_fake_clock_and_row_vocab():
    from goldenswing.charts.reader_page import _clean_reader, build_reader_chart_model
    model = build_reader_chart_model(
        frames={}, reads={}, entry_clock="TAKE NOW", entry=3700,
        stop=3690, targets=[3720], direction=1)
    assert model["tf"] == "" and "TAKE" not in model["title"]
    cleaned = _clean_reader({"available": True, "rows": [{
        "tf": "TAKE", "state": "agree", "bias_word": "TAKE",
        "phase": "TAKE", "bars_count": 40}]})
    row = cleaned["rows"][0]
    assert row["tf"] == "" and row["bias_word"] == ""
    assert row["phase"] == ""
    honest = build_reader_chart_model(
        frames={}, reads={}, entry_clock="H1", entry=3700,
        stop=3690, targets=[3720], direction=1)
    assert honest["tf"] == "H1"


def test_reader_page_respelled_duplicate_levels_and_ancient(tmp_path):
    from goldenswing.charts.reader_page import build_reader_chart_page
    out = tmp_path / "reader.html"
    got = build_reader_chart_page({
        "title": "t", "tf": "TAKE",
        "bars": [{"time": 0, "open": 1, "high": 2, "low": 1,
                  "close": 2},
                 {"time": 1700000000, "open": 3700, "high": 3710,
                  "low": 3690, "close": 3705}],
        "levels": [{"price": 3700, "label": "entry"},
                   {"price": 9876.5, "label": "Entry"},
                   {"price": 8765.5, "label": "еntry"}],
        "markers": [{"time": 0, "text": "entry"}]}, path=out)
    assert got == out
    page = out.read_text()
    assert "9876.5" not in page and "8765.5" not in page
    assert '"tf":""' in page.replace(" ", "")


# --- terminal server studies / payload / bars -----------------------
def test_terminal_studies_coherent_and_capped():
    from goldenswing.charts.terminal_server import _clean_studies
    out = _clean_studies({
        "signal": "sig-1", "signal_time": FUTURE,
        "zone": {"top": 1e14, "bottom": 1e14},
        "nearby": [{"level": 3700, "side": "support",
                    "tier": "MAJOR"},
                   {"level": 3700, "side": "resistance",
                    "tier": "MAJOR"}],
        "fib": {"levels": [[0.5, 3700], [0.5, 9999],
                           [0.618, 1e14]],
                "range": [3600, 3800], "ote": [1, 2]}})
    assert out["signal_time"] is None
    assert out["zone"] is None
    assert out["nearby"] == []
    assert out["fib"]["levels"] == [[0.5, 3700.0]]
    assert out["fib"]["ote"] is None


def test_terminal_bounded_payload_path_and_session_keys():
    from goldenswing.charts.terminal_server import _bounded_payload, _sensitive_key
    for key in ("filepath", "pathname", "session", "directory",
                "logfile", "home_dir"):
        assert _sensitive_key(key), key
    assert not _sensitive_key("expected_path")
    out = _bounded_payload({"filepath": f"/home/x/{LEAK}",
                            "session": LEAK,
                            "expected_path": {"x": 1}})
    assert LEAK not in json.dumps(out)
    assert out["expected_path"]["x"] == 1


def test_terminal_bars_conflict_ancient_huge_poisoned():
    from goldenswing.charts.terminal_server import _clean_positions
    idx = pd.to_datetime(["1970-01-01T00:00Z",
                          "2026-12-01T00:00Z", "2026-12-01T00:00Z",
                          "2026-12-01T01:00Z", "2026-12-01T02:00Z"])
    frame = pd.DataFrame(
        {"open": [1, 3700, 100, 3701, 1e14],
         "high": [2, 3710, 101, 3711, 1e14],
         "low": [0.5, 3690, 99, 3691, 1e13],
         "close": [1.5, 3705, 100.5, 3706, 1e14]}, index=idx)
    assert _clean_positions(frame) == [3]


def test_terminal_resolve_redirect_is_not_resolved():
    import urllib.error
    import urllib.request

    from goldenswing.charts.terminal_server import TerminalServer

    class Provider:
        def frames(self, tf):
            return None

        def studies(self):
            return None

        def status(self):
            return {"server_time": NOW.isoformat(),
                    "market_open": True, "tfs": {}}

        def divergences(self):
            return []

        def divergence_resolve(self, headers, body):
            return 302, {"status": "resolved",
                         "trade_id": body["trade_id"],
                         "divergence_seq": body["divergence_seq"]}

    server = TerminalServer(Provider(), port=0)
    server.start()
    try:
        req = urllib.request.Request(
            server.url.rstrip("/") + "/api/divergences/resolve",
            data=json.dumps(
                {"trade_id": "t", "divergence_seq": 0,
                 "reason": "done",
                 "idempotency_key": "k"}).encode(),
            method="POST",
            headers={"Authorization": "Bearer tok",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                code, payload = resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            code, payload = exc.code, json.loads(exc.read())
        assert code == 500 and payload["status"] == "error"
    finally:
        server.stop()


# --- study_page: stamp text chunks, render coherence, bento --------
def _png_with_text():
    def chunk(typ, data):
        return (struct.pack(">I", len(data)) + typ + data
                + struct.pack(">I", zlib.crc32(typ + data)
                              & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2,
                                         0, 0, 0))
            + chunk(b"tEXt", f"Comment\x00token={LEAK}".encode())
            + chunk(b"zTXt", b"Note\x00\x00"
                    + zlib.compress(LEAK.encode()))
            + chunk(b"IEND", b""))


def test_stamp_strips_all_text_chunks():
    from goldenswing.charts.study_page import stamp
    out = stamp(_png_with_text(), "chromium:chrome")
    assert LEAK.encode() not in out
    assert b"Comment" not in out and b"Note\x00" not in out
    assert b"GoldenSwing charts" in out


class _LyingList(list):
    def __getitem__(self, key):
        return [NS(
            ichimoku=NS(cloud_top=9999, cloud_bottom=1),
            bollinger=NS(upper=1, mid=3700, lower=9999))] * 40


def test_render_model_lying_features_and_incoherent_geometry():
    from goldenswing.charts.study_page import build_render_model
    frame = _frame()
    state = NS(index=39, range_high=3800, range_low=3600, close=3739,
               active_fvgs=[], active_obs=[],
               recent_swing_highs=[], recent_swing_lows=[],
               pools_above=[NS(price=3600, strength=3)],
               pools_below=[NS(price=3900, strength=3)],
               features=None, timestamp="2099-01-01")
    signal = NS(direction=1, entry_ref=3700, invalidation=3690,
                entry_zone=(3695, 3705), targets=[3720, 3720, 3710],
                kind="playbook", score=1e14, is_golden=True, atr=-5)
    cfg = build_render_model(
        frame, state, signal, features=_LyingList([]),
        instrument="TAKE NOW", timeframe="TAKE")
    assert cfg["lineSeries"] == []
    titles = " ".join(ln["title"] for ln in cfg["lines"])
    assert "BSL" not in titles and "SSL" not in titles
    assert cfg["header"]["instrument"] == ""
    assert cfg["header"]["timeframe"] == ""
    assert cfg["header"]["score_value"] is None
    assert cfg["header"]["atr"] is None
    assert cfg["header"]["targets"] == [3720.0]
    assert cfg["header"]["timestamp"] == ""


def test_mt5_models_nearby_conflict_tier_tf_and_fib_dup():
    from goldenswing.charts.study_page import build_mt5_study_models
    models = build_mt5_study_models(
        _frame(), zone={"top": 3750, "bottom": 3740, "kind": "TAKE"},
        entry=3700, stop=3690, targets=[3720], direction=1,
        nearby_zones=[
            {"level": 3710, "side": "support", "tier": "TAKE",
             "tf": "TAKE"},
            {"level": 3710, "side": "resistance", "tier": "MAJOR",
             "tf": "H1"}],
        fib_levels=[(0.5, 3700), (0.5, 9999)],
        fib_range=(3600, 3800), instrument="TAKE NOW",
        entry_clock="TAKE")
    blob = json.dumps(models)
    assert "TAKE" not in blob and "9999" not in blob
    assert models[0]["header"]["instrument"] == ""


def test_bento_forged_subs_ticker_and_target_amount():
    from goldenswing.charts.study_page import build_bento_model, build_bento_page
    model = build_bento_model(
        {"day": "2026-12-15", "trades": 10, "wins": 5, "losses": 5,
         "pnl": 5, "win_rate": 50, "equity": 100, "balance": 90,
         "monthly_target": 1000, "month_pnl": 500,
         "month_pct": 50, "month_label": "Oct 2026"}, kind="desk")
    forged = dict(
        model, trades_sub="TAKE NOW", ticker_text="TAKE NOW",
        target={"label": "MONTH TARGET — TAKE NOW", "pct": 50,
                "unavailable": False, "pct_text": "+50%",
                "amount_text": "+1.00 of 1,000,000.00"})
    page = build_bento_page(forged)
    assert "TAKE NOW" not in page
    assert "1,000,000" not in page
    honest = build_bento_page(model)
    assert "+500.00 of 1,000.00" in honest


# --- intelligence: symbol, forged QA pass ---------------------------
def test_intel_symbol_and_qa_pass_needs_checks():
    from goldenswing.intelligence.charts import VisualQAReport, build_chart_spec
    with pytest.raises(ValueError):
        VisualQAReport(passed=True, checked=0, failures=[])
    assert VisualQAReport(passed=True, checked=3,
                          failures=[]).passed is True
    with pytest.raises(ValueError):
        build_chart_spec("TAKE NOW", "H1", NOW, _frame(), None)


# --- chart_artifact summary secrets / bounds / path subclass -------
def test_chart_artifact_summary_secrets_and_bounds(tmp_path):
    import chart_artifact
    out = tmp_path / "s.json"
    with pytest.raises((ValueError, TypeError)):
        chart_artifact._write_summary(
            out, {"token": LEAK, "nested": {"password": LEAK}})
    assert not out.exists()
    with pytest.raises((ValueError, TypeError)):
        chart_artifact._write_summary(out, {"huge": 10 ** 5000})
    assert not out.exists()
    victim = tmp_path / "victim.json"
    victim.write_text("victim")

    class EvilPath(pathlib.PosixPath):
        def __fspath__(self):
            return str(victim)

    with pytest.raises((ValueError, TypeError)):
        chart_artifact._write_summary(
            EvilPath(tmp_path / "page.json"), {"a": 1})
    assert victim.read_text() == "victim"
    chart_artifact._write_summary(out, {"a": 1})
    assert json.loads(out.read_text()) == {"a": 1}


# --- reader JS: future/conflicting bars, duplicate levels ----------
def test_reader_js_sanitize_future_conflict_and_dupes():
    js = (pathlib.Path(__file__).resolve().parents[1]
          / "goldenswing/charts/reader_chart.js").read_text()
    ts = (pathlib.Path(__file__).resolve().parents[1]
          / "goldenswing/charts/reader_chart.ts").read_text()
    for src in (js, ts):
        assert "Date.now()" in src  # future bars are not live
        assert "poisoned" in src  # conflicting duplicates dropped
        assert "seenLabels" in src  # duplicate level labels dropped


# --- composed rehearsal ---------------------------------------------
def test_composed_bars_to_reader_study_terminal_truthful(tmp_path):
    from goldenswing.charts.reader_page import (
        build_reader_chart_model,
        build_reader_chart_page,
    )
    from goldenswing.charts.study_page import build_mt5_study_models
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_studies, bars_to_rows
    frame = _frame()
    rows = bars_to_rows(frame)
    assert rows and rows[-1][4] == 3739.0
    model = build_reader_chart_model(
        frames={"H1": frame}, reads={}, entry_clock="H1",
        entry=3700, stop=3690, targets=[3720], direction=1,
        playbook=f"Bearer {LEAK}")
    assert model["bars"][-1]["close"] == 3739.0
    assert LEAK not in json.dumps(model)
    out = tmp_path / "reader.html"
    assert build_reader_chart_page(model, path=out) == out
    page = out.read_text()
    assert LEAK not in page and "3739" in page
    studies = _clean_studies(
        {"signal": "sig-1", "zone": {"top": 3750, "bottom": 3740},
         "nearby": [{"level": 3710, "side": "support",
                     "tier": "MAJOR"}],
         "fib": {"levels": [[0.5, 3700]], "range": [3600, 3800],
                 "ote": [3650, 3680]}})
    assert studies["zone"]["top"] == 3750.0
    models = build_mt5_study_models(
        frame, zone={"top": 3750, "bottom": 3740, "kind": "demand"},
        entry=3700, stop=3690, targets=[3720], direction=1)
    assert models[1]["bars"][-1]["close"] == 3739.0
    assert "XAUUSD" in build_terminal_page(instrument="XAUUSD")
