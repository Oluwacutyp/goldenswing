"""Charts round5 slice C: degenerate-input audit, fail-closed.

Terminal/desk/pages/studies/evidence/intelligence/chart_read:
unknown market fabricated CLOSED, malformed divergence payload
hidden as all-clear, LIVE without proof, secret keys in payloads,
FIFO write block, forged PNG stamps, bento numbers contradicting
their counts, warmup values dressed as studies, lying subclasses.
"""
import json
import os
import pathlib
import struct
import threading
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def _frame(n=40, start="2026-12-01", freq="1h", base=3700.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    close = [base + i for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [10.0] * n}, index=idx)


# --- terminal status: unknown market is not CLOSED -------------------
def test_unknown_market_is_unknown_not_closed():
    from goldenswing.charts.terminal_server import compute_status
    for junk in ("false", "true", 1, 0, None, [], float("nan")):
        out = compute_status(
            server_time=NOW.isoformat(), market_open=junk,
            last_bars={"H1": NOW.isoformat()}, now=NOW)
        assert out["market_open"] is None, junk
        # Unknown market cannot prove LIVE either.
        assert out["tfs"]["H1"]["stale"] is True, junk
    # Ancient server_time is not a server time.
    out = compute_status(server_time="2020-01-01T00:00:00Z",
                         market_open=True, last_bars={}, now=NOW)
    assert out["server_time"] == ""
    out = compute_status(
        server_time=(NOW + timedelta(hours=2)).isoformat(),
        market_open=True, last_bars={}, now=NOW)
    assert out["server_time"] == ""


def test_bounded_payload_strips_secret_keys_nested():
    from goldenswing.charts.terminal_server import _bounded_payload, filter_structure
    out = _bounded_payload({
        "token": "SECRET", "path": "/home/owner/x",
        "nested": {"api_key": "K", "password": "P",
                   "journal_path": "/j", "label": "ok",
                   "Authorization": "Bearer x"}})
    blob = json.dumps(out)
    for leak in ("SECRET", "/home/owner", "api_key", "password",
                 "journal_path", "Bearer"):
        assert leak not in blob
    assert out["nested"]["label"] == "ok"
    # The measured overlay key is not a filesystem path.
    assert _bounded_payload(
        {"expected_path": {"target_price": 1.0}}
    )["expected_path"]["target_price"] == 1.0
    st = filter_structure(
        {"expected_path": {"target_price": 1.0, "token": "SECRET2"},
         "missing": [{"what": "x", "reason": "y", "path": "/z"}]},
        ["expected_path"])
    assert "SECRET2" not in json.dumps(st)
    assert "/z" not in json.dumps(st)


class _Provider:
    def __init__(self, frame=None, hook=None, divergences=None):
        self._frame, self._hook = frame, hook
        self._divergences = divergences
        self.hook_calls = []

    def frames(self, tf):
        return self._frame

    def studies(self):
        return None

    def status(self):
        return {"server_time": NOW.isoformat(),
                "market_open": "false", "tfs": {}}

    def divergences(self):
        return self._divergences

    def divergence_resolve(self, headers, body):
        self.hook_calls.append((headers, body))
        return self._hook


def _serve(provider):
    from goldenswing.charts.terminal_server import TerminalServer
    server = TerminalServer(provider, port=0)
    server.start()
    return server


def _req(server, path, data=None, headers=None, method=None):
    req = urllib.request.Request(
        server.url.rstrip("/") + path, data=data,
        headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_status_route_unknown_market_and_mtf_stale_named():
    old = _frame(60, start="2026-12-01")  # last bar days old
    server = _serve(_Provider(old))
    try:
        code, body = _req(server, "/api/status")
        assert code == 200
        assert json.loads(body)["market_open"] is None
        code, body = _req(server, "/api/mtf")
        assert code == 200
        h1 = json.loads(body)["tfs"]["H1"]
        # Trend measured on old bars must carry its staleness.
        assert h1.get("stale") is True
    finally:
        server.stop()


def test_hook_reply_no_content_and_dup_content_type_refused():
    body = json.dumps({"trade_id": "t1", "divergence_seq": 0,
                       "reason": "checked",
                       "idempotency_key": "k1"}).encode()
    auth = {"Authorization": "Bearer tok",
            "Content-Type": "application/json"}
    # 204/101 hook replies cannot carry the JSON body we send:
    # protocol confusion, answered as a generic 500.
    for code in (204, 101, 304):
        provider = _Provider(hook=(code, {"status": "resolved",
                                          "error": {"token": "S"}}))
        server = _serve(provider)
        try:
            got, payload = _req(server, "/api/divergences/resolve",
                                data=body, headers=auth,
                                method="POST")
            assert got == 500, code
            assert b"SECRET" not in payload and b'"S"' not in payload
        finally:
            server.stop()
    # Duplicate Content-Type never reaches the hook.
    provider = _Provider(hook=(200, {"status": "resolved"}))
    server = _serve(provider)
    try:
        import http.client
        host, port = server.url.split("//")[1].strip("/").split(":")
        conn = http.client.HTTPConnection(host, int(port), timeout=5)
        conn.putrequest("POST", "/api/divergences/resolve")
        conn.putheader("Authorization", "Bearer tok")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Type", "text/plain")
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 400
        assert provider.hook_calls == []
    finally:
        server.stop()


def test_terminal_js_divergence_and_live_fail_closed():
    from goldenswing.charts.terminal import build_terminal_page
    page = build_terminal_page()
    # Malformed divergence payload (rows filtered away, total>0,
    # missing fields) must read unknown, never all-clear.
    assert "divergence status unknown" in page
    assert "malformed" in page
    # LIVE requires a parseable, non-future last_bar.
    assert "Date.parse(s.last_bar)" in page
    # Poll races: an older status/divergence reply cannot
    # overwrite a newer one.
    assert "pollSeq" in page
    # Stale-poll failures cannot overwrite a newer LIVE either:
    # every catch/else branch is sequence-guarded.
    assert page.count("seq!==pollSeq") >= 8
    # Flat bars: yRange pad never zero-span; zoom never exceeds
    # the bar count.
    assert "Math.max(mx-mn" in page
    assert "Math.min(bars.length" in page


# --- desk ticker / bento / desk web ----------------------------------
def test_ticker_live_symbol_and_measured_cap():
    from goldenswing.charts.desk import ticker_line
    line = ticker_line({"symbol": "LIVE", "price": 4000,
                        "tick_state": "stale", "tick_age_s": 9999,
                        "dxy_status": "measured (999999999 bars)",
                        "session": "ny"})
    assert not line.startswith("LIVE ")
    assert "999999999" not in line
    line = ticker_line({"symbol": "XAUUSD-LIVE", "price": 4000,
                        "tick_state": "live", "tick_age_s": 5})
    assert "LIVE" not in line.split("·")[0].replace("XAUUSD", "") \
        or "live" in line.lower().split("·")[0][7:]


def test_bento_sign_currency_halt_and_tolerances():
    from goldenswing.charts.study_page import build_bento_model
    # All wins but negative P&L / positive R: fabricated money.
    m = build_bento_model(
        {"trades": 3, "wins": 3, "losses": 0, "pnl": -500,
         "r_net": 2.0, "win_rate": 100}, kind="desk")
    assert m["pnl"] is None and m["pnl_text"] == "—"
    # All losses but positive P&L.
    m = build_bento_model(
        {"trades": 2, "wins": 0, "losses": 2, "pnl": 500},
        kind="desk")
    assert m["pnl"] is None
    # R sign contradicting P&L sign is dropped.
    m = build_bento_model(
        {"trades": 2, "wins": 1, "losses": 1, "pnl": 100,
         "r_net": -1.0}, kind="desk")
    assert "-1.00R" not in m["pnl_sub"]
    # Currency / halt reason cannot forge a line or leak a path.
    m = build_bento_model(
        {"trades": 1, "wins": 1, "losses": 0, "pnl": 10,
         "currency": "LIVE +999", "halted": True,
         "halt_reason": "/home/owner token=SECRET"}, kind="desk")
    blob = json.dumps(m)
    assert "LIVE +999" not in blob
    assert "/home/owner" not in blob and "SECRET" not in blob
    # Win-rate / month-% text must agree with counts to rounding.
    m = build_bento_model(
        {"trades": 3, "wins": 1, "losses": 2, "pnl": 10,
         "win_rate": 34.3, "monthly_target": 1000,
         "month_pnl": 0, "month_pct": 0.9}, kind="desk")
    assert m["win_rate_text"] is None
    assert m["target"]["unavailable"] is True


def test_bento_page_forged_texts_rederived():
    from goldenswing.charts.study_page import build_bento_model, build_bento_page
    m = build_bento_model(
        {"day": "2026-12-15", "trades": 2, "wins": 1, "losses": 1,
         "pnl": -5, "win_rate": 50, "drawdown_pct": 0.10,
         "drawdown_limit": 0.15}, kind="desk")
    forged = dict(m, pnl_text="+999,999", win_rate_text="100%",
                  day="LIVE NOW", drawdown_text="0.0%",
                  drawdown_state="all clear",
                  halt_badge="RISK HALT ACTIVE — forged")
    page = build_bento_page(forged)
    for leak in ("+999,999", "LIVE NOW", "all clear", "forged"):
        assert leak not in page
    assert "-5.00" in page


def test_desk_web_win_rate_granularity():
    from goldenswing.charts.desk_web import render_desk_web
    page = render_desk_web({
        "evaluated": 10, "proposed": 10, "participation_rate": 1,
        "closed": 3, "expectancy": 0.5, "win_rate": 0.5,
        "by_playbook": {"x": {"closed": 3, "expectancy": 0.5,
                              "win_rate": 0.5}}})
    # 50% of 3 closed is 1.5 wins: impossible, named / dashed.
    assert "contradict" in page or "50%" not in page


def test_tiles_lying_float_and_fig_leak():
    from goldenswing.charts import tiles
    class LyingFloat(float):
        def __float__(self):
            return 0.0
    # Exact underlying value (0.20) is read, not the lie (0.0).
    assert tiles._num(LyingFloat(0.20)) == 0.20


# --- reader page ------------------------------------------------------
def test_reader_page_deep_whitelist(tmp_path):
    from goldenswing.charts.reader_page import build_reader_chart_page
    out = tmp_path / "reader.html"
    got = build_reader_chart_page({
        "title": "t", "bars": [],
        "levels": [{"price": 4000, "label": "x",
                    "token": "SECRETLEAK5C"}],
        "fib": [{"frac": 0.5, "price": 4000,
                 "path": "/home/leak5c"}],
        "trendlines": [{"p1": {"time": 1, "price": 2,
                               "token": "S2LEAK5C"},
                        "p2": {"time": 3, "price": 4},
                        "color": "red;evil", "label": "L"}],
        "rsi": [{"time": 1, "value": 999,
                 "path": "/home/leak5y"}],
        "markers": [{"time": 1, "text": "m",
                     "token": "S3LEAK5C"}],
    }, path=out)
    assert got == out
    page = out.read_text()
    # Distinctive leak tokens (battery77 B): the old "S3"
    # needle is a substring of "US30" in the vendored reader
    # JS, so it matched the bundle itself, never a leak.
    for leak in ("SECRETLEAK5C", "/home/leak5c",
                 "/home/leak5y", "S2LEAK5C", "S3LEAK5C",
                 '"value":999'):
        assert leak not in page
    # Both halves: the honest level/fib still ride the page.
    assert '"price":4000' in page.replace(" ", "")
    assert '"label":"x"' in page.replace(" ", "")


def test_reader_page_fifo_refused_not_blocked(tmp_path):
    from goldenswing.charts.reader_page import build_reader_chart_page
    fifo = tmp_path / "page.html"
    os.mkfifo(fifo)
    result = []
    t = threading.Thread(
        target=lambda: result.append(
            build_reader_chart_page({"title": "t", "bars": []},
                                    path=fifo)),
        daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive(), "reader writer blocked on FIFO"
    assert result == [None]


def test_reader_model_geometry_ladder_and_direction():
    from goldenswing.charts.reader_page import build_reader_chart_model
    frame = _frame(40)
    # No direction: stop/target sides are unknowable, not drawn.
    m = build_reader_chart_model(
        frames={"H1": frame}, reads={}, entry_clock="H1",
        entry=3700, stop=3690, targets=[3720], direction=0)
    labels = [lv["label"] for lv in m["levels"]]
    assert "stop" not in labels
    assert not any(x.startswith("target") for x in labels)
    # Ladder must ascend away from entry; duplicates/non-monotonic
    # legs are dropped, labels keep true ranks of kept legs.
    m = build_reader_chart_model(
        frames={"H1": frame}, reads={}, entry_clock="H1",
        entry=3700, stop=3690, targets=[3720, 3710, 3720, 3740],
        direction=1)
    prices = [lv["price"] for lv in m["levels"]
              if lv["label"].startswith("target")]
    assert prices == [3720.0, 3740.0]


# --- tv / study pages -------------------------------------------------
def test_tv_future_marker_ema_warmup_fresh_line():
    from goldenswing.charts import tv_page
    idx = _frame(40).index
    future = int(idx[-1].timestamp()) + 10 * 86400
    assert tv_page._ts_to_pos(idx, future) is None
    ema = tv_page._ema(np.array([100.0, 101.0, 102.0]), 21)
    assert np.isnan(ema).all()  # warmup is absent, not the close
    line = tv_page._fresh_line(
        "H1", {"H1": {"last_bar": "LIVE NOW", "quality": "perfect"}})
    assert "LIVE NOW" not in line and "perfect" not in line
    line = tv_page._fresh_line(
        "H1", {"H1": {"last_bar": "2026-12-16T11:00:00+00:00",
                      "quality": "ok"}})
    assert "2026-12-16" in line


def test_tv_clean_cfg_band_and_tag_shapes():
    from goldenswing.charts import tv_page
    cfg = tv_page._clean_cfg({
        "bars": [],
        "bands": [{"top": 10, "bottom": 5, "from": 200, "to": 100}],
        "edgeTags": [{"price": None, "edge": "top", "text": "↑ X"}]})
    assert cfg["bands"] == []
    assert cfg["edgeTags"] == []


def test_study_chart_page_deep_whitelist():
    from goldenswing.charts.study_page import build_chart_page
    page = build_chart_page({
        "bars": [], "header": {"instrument": "XAUUSD"},
        "lines": [{"price": 4000, "title": "x", "token": "SECRET",
                   "path": "/home/x"}],
        "markers": [{"time": 1, "text": "m", "token": "S2"}],
        "lineSeries": [{"points": [{"time": 1, "value": 2,
                                    "token": "S3"}],
                        "color": "#fff"}]})
    for leak in ("SECRET", "/home/x", "S2", "S3"):
        assert leak not in page


def test_study_render_zone_future_created_not_full_history():
    from goldenswing.charts.study_page import build_render_model
    frame = _frame(40)
    zone = NS(top=3750.0, bottom=3740.0, created_at=9999,
              direction=1)
    state = NS(index=39, range_high=None, range_low=None,
               close=3739.0, active_fvgs=[zone], active_obs=[],
               pools_above=[], pools_below=[], features=None,
               recent_swing_highs=[], recent_swing_lows=[],
               timestamp=frame.index[-1])
    cfg = build_render_model(frame, state)
    # A zone created after the signal bar is lookahead: absent.
    assert cfg["bands"] == []


def test_png_stamp_forged_chunks_and_rung():
    from goldenswing.charts.screenshot import read_png_text
    from goldenswing.charts.study_page import stamp
    def chunk(typ, data):
        return (struct.pack(">I", len(data)) + typ + data
                + struct.pack(">I", zlib.crc32(typ + data)
                              & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    forged = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
              + chunk(b"tEXt", b"Renderer\x00lightweight-charts-FAKE")
              + chunk(b"tEXt", b"Software\x00Evil")
              + chunk(b"IEND", b""))
    out = stamp(forged, None)
    assert out.count(b"Renderer\x00") == 1
    assert read_png_text(out)["Renderer"] == "matplotlib-fallback"
    assert b"FAKE" not in out and b"Evil" not in out
    out = stamp(forged, "evil\nRenderer forged")
    assert b"\n" not in read_png_text(out)["Renderer"].encode()
    assert "forged" not in read_png_text(out)["Renderer"]


# --- studies ----------------------------------------------------------
def test_studies_partial_ohlc_and_shuffled_clock():
    from goldenswing.charts.studies import study_series
    idx = pd.date_range("2026-01-01", periods=40, freq="h", tz="UTC")
    close = np.linspace(100, 139, 40)
    # No open column, high below close: impossible bars must not
    # compute ATR/VWAP as if sound.
    f = pd.DataFrame({"high": close - 5, "low": close - 10,
                      "close": close, "volume": [1.0] * 40},
                     index=idx)
    for kind, comp in (("atr_band", "upper"), ("vwap", "vwap")):
        out = study_series(f, kind)
        assert out is None or np.isnan(out[comp]).all()
    # Descending clock: future bars would compute into the past.
    f2 = _frame(40).iloc[::-1]
    assert study_series(f2, "ema_pair") is None


def test_volume_profile_ordering(monkeypatch):
    import goldenswing.live.developing_value as dv
    from goldenswing.charts import studies
    monkeypatch.setattr(
        dv, "current_developing",
        lambda frame: {"poc": 5000.0, "vah": 4100.0, "val": 3900.0})
    assert studies.study_levels(_frame(40), "volume_profile") is None


# --- evidence ---------------------------------------------------------
def test_evidence_state_respelled_notes():
    from goldenswing.charts.evidence_surface import _state_of
    assert _state_of(
        {"notes": "does not reproduce on this feed"}
    ) == "does_not_reproduce"
    assert _state_of({"notes": " unvalidated — forward only"}
                     ) == "unvalidated"
    assert _state_of({"notes": "measured +0.2R"}) == "measured"
    assert _state_of({"notes": "uncertain boundary"}) == "uncertain"


def test_evidence_render_empty_groups_omitted():
    from goldenswing.charts.evidence_surface import render_evidence_section
    html = render_evidence_section({
        "verdict_line": "x", "census": [],
        "groups": [{"title": "Measured", "meaning": "m",
                    "playbooks": []}],
        "shared_decision_inputs": [],
        "shared_management_only": []})
    assert "Measured" not in html
    assert "no census" in html.lower() or "census" not in html.lower()


# --- intelligence charts ----------------------------------------------
def test_intel_title_stale_word_and_swing_anchor():
    from goldenswing.intelligence.charts import ChartSpec
    spec = ChartSpec(timeframe="H1",
                     as_of=pd.Timestamp("2026-12-16", tz="UTC"),
                     candles=[], title="STALENESS study")
    assert "[STALE]" in spec.as_dict()["title"]


def test_intel_bundle_targets_capped_outcome_sign():
    import tempfile

    from goldenswing.intelligence.charts import render_bundle_page
    bundle = NS(
        charts={}, symbol="XAUUSD",
        as_of=pd.Timestamp("2026-12-16", tz="UTC"),
        setup=NS(playbook="p", setup_id="s", direction=1,
                 entry=3700, stop=3690,
                 targets=[3700 + i for i in range(5000)],
                 role_map=NS(context_tf="H1", formation_tf="H1",
                             refinement_tf="M15", trigger_tf="M5",
                             entry_tf="M5", management_tf="M15",
                             invalidation_tf="H1",
                             expected_horizon="1d")),
        outcome=NS(filled=True, fill_price=3700, exit_price=3720,
                   exit="target", r_net=-2.0),
        relationships=NS(plain_language="r"),
        thesis=NS(formed="f", triggered="t", confirms="c",
                  invalidates="i"),
        feed_snapshot_id="snap", strategy_version="v1")
    with tempfile.TemporaryDirectory(
            dir=os.path.expanduser("~/workspace/gs-chart5c-scratch")
    ) as td:
        path = render_bundle_page(bundle, os.path.join(td, "b.html"))
        page = pathlib.Path(path).read_text()
    # Target exit with negative R is not a fill fact.  Since
    # intel8c only an exact SimulatedOutcome cohering with the
    # setup renders a fill at all; this namespace outcome is
    # "not recorded", never dressed as filled or not-filled.
    assert "not recorded" in page
    assert "-2.00R" not in page
    assert "8,699" not in page and "8699" not in page


def test_intel_write_through_symlinked_parent_refused(tmp_path):
    from goldenswing.intelligence.charts import _write_page
    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "link"
    link.symlink_to(victim, target_is_directory=True)
    with pytest.raises(ValueError):
        _write_page(link / "page.html", "<html>x</html>", "chart page")
    assert list(victim.iterdir()) == []


# --- chart_read -------------------------------------------------------
def test_chart_read_contradictions_sanitized():
    from goldenswing.live.chart_read import ChartRead
    r = ChartRead(
        tf="H1", bias=1, phase="range",
        swings_high=[(999, 4000.0), (10, 4010.0)],
        trendline_high=((999, 4000.0), (1000, 4010.0)),
        fib_levels=[(0.5, 1.0)], fib_range=(4100.0, 3900.0),
        ote_band=(4200.0, 3800.0),
        poc=5000.0, vah=4100.0, val=3900.0,
        zones=[{"kind": "support", "level": 3950.0, "top": 3960.0,
                "bottom": 3940.0, "index": 999}],
        displacement="absent", displacement_direction=1,
        displacement_atr=5.0, acceptance="absent",
        acceptance_direction=1, acceptance_closes=9,
        follow_through="absent", follow_through_direction=-1,
        bars_count=20)
    d = r.to_dict()
    assert d["phase"] == "unknown"
    assert d["swings_high"] == [[10, 4010.0]]
    assert d["trendline_high"] is None
    assert d["fib_levels"] == [] and d["ote_band"] is None
    assert d["poc"] is None
    assert d["zones"] == []
    assert d["displacement_direction"] == 0
    assert d["displacement_atr"] is None
    assert d["acceptance_closes"] == 0
    assert d["acceptance_direction"] == 0
    assert d["follow_through_direction"] == 0


def test_chart_read_atr_warmup_and_junk_tf():
    from goldenswing.live.chart_read import atr_of, poc_window_bars
    assert atr_of(_frame(2)) is None
    assert atr_of(_frame(14)) is None
    assert atr_of(_frame(40)) is not None
    with pytest.raises(ValueError):
        poc_window_bars(["H1"])


def test_chart_read_lying_real_price():
    from goldenswing.live.chart_read import ChartRead
    class LyingFloat(float):
        def __float__(self):
            return 9999.0
    r = ChartRead(tf="H1", poc=LyingFloat(4000.0), bars_count=20)
    assert r.poc == 4000.0  # exact underlying, never the lie
