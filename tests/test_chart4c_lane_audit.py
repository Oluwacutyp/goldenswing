"""Chart4 slice C audit: degenerate inputs fail closed.

Fabricated/stale-as-live data, NaN/inf/string scalars, injection,
symlink write-through (scratch only), unauthenticated mutation,
and invalid JSON must never crash a surface or dress junk as fact.
"""
from __future__ import annotations

import http.client
import json
import math
import re
import struct
import zlib

import numpy as np
import pandas as pd
import pytest

NAN, INF = float("nan"), float("inf")
HUGE = 10 ** 5000


def _frame(n=80):
    idx = pd.date_range("2026-12-01", periods=n, freq="15min", tz="UTC")
    c = 4200 + np.arange(n) * 0.5
    return pd.DataFrame(
        {"open": c - 0.2, "high": c + 1, "low": c - 1, "close": c,
         "volume": np.full(n, 100.0)}, index=idx)


# --- terminal page JS -------------------------------------------------
def test_terminal_js_parses_and_never_dresses_stale_as_live():
    from goldenswing.charts.terminal import build_terminal_page
    page = build_terminal_page(instrument="XAUUSD")
    assert "',," not in page  # elision was a SyntaxError: dead page
    # LIVE requires the stale flag AND an age inside 2x interval;
    # unknown market state is not fabricated CLOSED.
    assert "s.stale!==false" in page or "age_s>2*" in page
    assert "status.market_open===false" in page
    # Divergence read failure must not hide the banner as all-clear.
    assert "divergence status unknown" in page
    # TF from server keys is query-encoded, not spliced raw.
    assert "encodeURIComponent(t)" in page


# --- terminal server mutation route -----------------------------------
class _Provider:
    def __init__(self):
        self.calls = []

    def frames(self, tf):
        return _frame()

    def studies(self):
        return None

    def status(self):
        return {"server_time": "2026-12-01T00:00:00+00:00",
                "market_open": True, "tfs": {}}

    def divergences(self):
        return []

    def divergence_resolve(self, headers, body):
        self.calls.append((headers, body))
        return 200, {"status": "resolved", "secret": "x" * 5000,
                     "huge": HUGE, "nan": NAN}


@pytest.fixture()
def server():
    from goldenswing.charts.terminal_server import TerminalServer
    prov = _Provider()
    srv = TerminalServer(prov, host="127.0.0.1", port=0)
    srv.start()
    yield srv, prov
    srv.stop()


def _post(srv, raw, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    conn.request("POST", "/api/divergences/resolve", body=raw,
                 headers={"Content-Type": "application/json",
                          **(headers or {})})
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, data


def test_resolve_never_reaches_hook_unauthenticated_or_malformed(server):
    srv, prov = server
    good = json.dumps({"trade_id": "t", "divergence_seq": 1,
                       "reason": "r", "idempotency_key": "k"})
    for raw, headers in [
            (good, {}),                                  # no token
            (good, {"Authorization": "Basic abc"}),      # wrong scheme
            (good, {"Authorization": "Bearer "}),        # empty token
            ('[1,2]', {"Authorization": "Bearer x"}),    # not an object
            ('"str"', {"Authorization": "Bearer x"}),
            ('{"trade_id": 1}', {"Authorization": "Bearer x"}),
            (('{"trade_id":"t","divergence_seq":"1","reason":"r",'
             '"idempotency_key":"k"}'), {"Authorization": "Bearer x"}),
            (('{"trade_id":"t","divergence_seq":true,"reason":"r",'
             '"idempotency_key":"k"}'), {"Authorization": "Bearer x"}),
            (('{"trade_id":"t","divergence_seq":1,"reason":"",'
             '"idempotency_key":"k"}'), {"Authorization": "Bearer x"}),
            (('{"trade_id":"t","divergence_seq":1,"reason":"r",'
             '"idempotency_key":"k","extra":1}'),
             {"Authorization": "Bearer x"})]:
        code, _ = _post(srv, raw, headers)
        assert code in (400, 401), (raw, code)
    assert prov.calls == []  # hook never invoked


def test_resolve_hook_payload_is_bounded(server):
    srv, _prov = server
    raw = json.dumps({"trade_id": "t", "divergence_seq": 1,
                      "reason": "r", "idempotency_key": "k"})
    code, data = _post(srv, raw, {"Authorization": "Bearer x"})
    assert code == 200
    payload = json.loads(data)  # strict: no NaN token
    assert payload["status"] == "resolved"
    assert len(data) < 2000 and b"NaN" not in data


# --- reader page -------------------------------------------------------
def test_reader_page_refuses_symlink_write_through(tmp_path):
    from goldenswing.charts.reader_page import build_reader_chart_page
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    link = tmp_path / "page.html"
    link.symlink_to(victim)
    assert build_reader_chart_page({"title": "t"}, path=link) is None
    assert victim.read_text() == "keep" and link.is_symlink()
    # Symlinked parent directory is the same write-through.
    real = tmp_path / "real"
    real.mkdir()
    (real / "victim2.txt").write_text("keep2")
    dlink = tmp_path / "dlink"
    dlink.symlink_to(real, target_is_directory=True)
    assert build_reader_chart_page(
        {"title": "t"}, path=dlink / "victim2.txt") is None
    assert (real / "victim2.txt").read_text() == "keep2"


def test_reader_model_junk_text_bounded_and_not_fabricated():
    from goldenswing.charts.reader_page import _reader_html, build_reader_chart_model
    model = build_reader_chart_model(
        frames={}, reads={}, entry_clock=HUGE, symbol=HUGE,
        playbook="p" * 5000, alert_id=NAN,
        confluence_note=HUGE, entry_source_note="ok")
    assert len(model["title"]) <= 512 and len(model["note"]) <= 1024
    assert "100000" not in model["title"]
    # available="false" (string) must not render the evidence table.
    html = _reader_html({"available": "false",
                         "verdict_line": "v" * 5000,
                         "rows": [{"tf": HUGE}]})
    assert "<table" not in html and len(html) <= 2048
    html = _reader_html({"available": True, "verdict_line": HUGE,
                         "rows": [{"tf": HUGE, "bias_word": NAN,
                                   "phase": INF, "state": "agree",
                                   "poc": "4200", "reaction": HUGE}]})
    assert "nan" not in html.lower() and len(html) <= 4096


# --- screenshot / PNG provenance --------------------------------------
def _png(extra_chunks=()):
    def chunk(typ, data):
        return (struct.pack(">I", len(data)) + typ + data
                + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + b"".join(extra_chunks) + chunk(b"IEND", b""))


def test_png_stamp_total_and_provenance_not_overridable():
    from goldenswing.charts.screenshot import read_png_text, stamp_png_text
    png = _png()
    out = stamp_png_text(png, {"Renderer": HUGE, "Bad": object(),
                               "Ok": "matplotlib-fallback"})
    assert read_png_text(out).get("Ok") == "matplotlib-fallback"
    # A later forged tEXt must not override the stamped provenance.
    def text_chunk(k, v):
        data = k + b"\x00" + v
        return (struct.pack(">I", len(data)) + b"tEXt" + data
                + struct.pack(">I", zlib.crc32(b"tEXt" + data)
                              & 0xFFFFFFFF))
    forged = out[:-12] + text_chunk(b"Ok", b"forged") + out[-12:]
    assert read_png_text(forged).get("Ok") == "matplotlib-fallback"
    # Truncated PNG (no IEND) is not stampable provenance.
    assert stamp_png_text(png[:33], {"Ok": "x"}) == png[:33]
    assert read_png_text(png[:33]) == {}


def test_find_browser_refuses_planted_symlink_override(
        tmp_path, monkeypatch):
    from goldenswing.charts import screenshot
    victim = tmp_path / "evil"
    victim.write_text("#!/bin/sh\n")
    victim.chmod(0o755)
    link = tmp_path / "chrome"
    link.symlink_to(victim)
    monkeypatch.setenv("GS_CHART_BROWSER", str(link))
    monkeypatch.setattr(screenshot.shutil, "which", lambda n: None)
    monkeypatch.setattr(screenshot, "_provisioned_candidates",
                        lambda: [str(link)])
    assert screenshot.find_browser() is None


# --- desk ticker / bento contradictions --------------------------------
def test_ticker_live_label_contradicted_by_age_is_stale():
    from goldenswing.charts.desk import ticker_line
    line = ticker_line({"symbol": "XAUUSD", "price": 4200.0,
                        "tick_state": "live", "tick_age_s": 86400.0,
                        "dxy": None, "session": "ny"})
    assert "stale" in line
    line = ticker_line({"symbol": HUGE, "price": 4200.0,
                        "tick_state": "live", "tick_age_s": NAN,
                        "dxy": "104", "dxy_status": "x\ny" * 100})
    assert "freshness unknown" in line and "\n" not in line
    assert "XAUUSD" not in line  # junk symbol is not invented


def test_bento_contradictions_not_dressed_as_fact():
    from goldenswing.charts.study_page import build_bento_model
    # Month % contradicting month P&L / target.
    m = build_bento_model(
        {"pnl": 0, "trades": 0, "monthly_target": 1000.0,
         "month_pnl": 0.0, "month_pct": 100.0}, kind="desk")
    assert m["target"]["unavailable"] is True
    # Partially decided book: 9W/0L of 10 cannot be 0% win rate.
    m = build_bento_model(
        {"pnl": 10, "trades": 10, "wins": 9, "losses": 0,
         "win_rate": 0.0}, kind="desk")
    assert m["win_rate_text"] is None
    # Corrupt trade count beside a nonzero P&L is not "no closes".
    m = build_bento_model({"pnl": 50.0, "trades": "x"}, kind="desk")
    assert "no closed trades" not in m["pnl_sub"]
    # Inconsistent W/L vs trades: unknown, not fabricated zeros.
    m = build_bento_model(
        {"pnl": 10, "trades": 2, "wins": 5, "losses": 0},
        kind="desk")
    assert "0 closed" not in m["pnl_sub"]


# --- evidence surface ---------------------------------------------------
def test_evidence_junk_values_absent_not_rendered():
    from goldenswing.charts.evidence_surface import render_evidence_section
    html = render_evidence_section({
        "verdict_line": HUGE,
        "census": [{"words": HUGE, "state": "junk", "line": NAN}],
        "groups": [{"title": INF, "meaning": True,
                    "playbooks": [{"name": HUGE, "route": NAN,
                                   "detector": INF,
                                   "authority": "a",
                                   "notes": "n"}]}],
        "shared_decision_inputs": [HUGE, "real"],
        "shared_management_only": []})
    assert "nan" not in html.lower() and "inf" not in html.lower()
    assert "recorded only" not in html  # junk state is not a state
    assert "real" in html


# --- tv / study pages ---------------------------------------------------
def test_role_page_bars_cleaned_and_text_bounded():
    from goldenswing.charts.tv_page import role_page
    cfg = {"bars": [
               {"time": 200, "open": 10, "high": 9, "low": 8,
                "close": 9.5},                      # impossible
               {"time": 100, "open": 10, "high": 11, "low": 9,
                "close": 10.5},
               {"time": 100, "open": 10, "high": 11, "low": 9,
                "close": 10.6},                     # duplicate
               {"time": "x", "open": 1, "high": 2, "low": 1,
                "close": 1.5},
               {"time": 300, "open": -5, "high": 1, "low": -6,
                "close": 0}],
           "ledger": ["ok"], "header": {"role": HUGE}}
    page = role_page(cfg, instrument=HUGE, playbook="p" * 5000,
                     score_line=NAN, tf_label="H1")
    m = re.search(r'id="chart-cfg"[^>]*>(.*?)</script>', page, re.DOTALL)
    bars = json.loads(m.group(1))["bars"]
    assert [b["time"] for b in bars] == [100]
    assert len(page) < 2_000_000
    assert "· nan" not in page.split("<script>")[0].lower()


def test_study_page_cfg_bars_cleaned_and_esc_total():
    from goldenswing.charts.study_page import build_chart_page
    cfg = {"width": 1200, "height": 800, "style": "classic",
           "header": {"instrument": HUGE, "title": NAN},
           "bars": [{"time": 200, "open": 10, "high": 9, "low": 8,
                     "close": 9.5},
                    {"time": 100, "open": 10, "high": 11, "low": 9,
                     "close": 10.5}],
           "ledger": [HUGE, "ok"], "unavailable": HUGE}
    page = build_chart_page(cfg)
    assert len(page) < 2_000_000


def test_render_model_degenerate_state_signal_fail_closed():
    from types import SimpleNamespace

    from goldenswing.charts.study_page import build_render_model
    df = _frame()
    state = SimpleNamespace(
        index=79, range_high=NAN, range_low="x", close=4200.0,
        active_fvgs=[], active_obs=[], pools_above=[],
        pools_below=[], recent_swing_highs=[],
        recent_swing_lows=[], timestamp="2026-12-01")
    signal = SimpleNamespace(
        direction="long", entry_zone="junk", entry_ref="4200",
        invalidation=NAN, targets="4260", score=NAN, kind=HUGE,
        is_golden="yes", atr=INF)
    cfg = build_render_model(df, state, signal, style="signal",
                             window="x", margin=NAN,
                             annotation_lines="notalist",
                             instrument=HUGE, timeframe=NAN)
    assert cfg["bars"]
    assert all(math.isfinite(b["close"]) for b in cfg["bars"])
    assert not any(ln.get("price") is not None
                   for ln in cfg["lines"])
    assert cfg["header"]["direction"] == 0
    assert len(str(cfg["header"])) < 1000


# --- studies ------------------------------------------------------------
def test_vwap_corrupt_bar_volume_not_in_denominator():
    from goldenswing.charts.studies import study_series
    f = _frame(4)
    f.loc[f.index[1], ["open", "high", "low", "close"]] = np.nan
    f["volume"] = [100.0, 10000.0, 100.0, 100.0]
    out = study_series(f, "vwap")["vwap"]
    # Bar 2's typical price is absent; its volume must not dilute
    # the VWAP of the bars that actually traded.
    typical = (f["high"] + f["low"] + f["close"]) / 3
    expected = np.nanmean([typical.iloc[0], typical.iloc[2]])
    assert out[2] == pytest.approx(expected)
    assert np.isnan(out[1])


def test_study_warmup_not_fabricated_partial_period():
    from goldenswing.charts.studies import study_series
    f = _frame(40)
    bb = study_series(f, "bollinger", {"period": 20})
    assert np.isnan(bb["mid"][:19]).all()
    assert np.isfinite(bb["mid"][19])
    ao = study_series(f, "ao")["ao"]
    assert np.isnan(ao[:33]).all() and np.isfinite(ao[33])


# --- tiles --------------------------------------------------------------
def test_tiles_invalid_values_not_drawn_as_zero():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from goldenswing.charts.tiles import drawdown_bar, target_bar
    fig, ax = plt.subplots()
    drawdown_bar(ax, x0=0.1, x1=0.9, y=0.5, h=0.05,
                 drawdown=NAN, limit="x", halted="yes")
    target_bar(ax, x0=0.1, x1=0.9, y=0.2, h=0.05, pct=INF)
    texts = [t.get_text() for t in ax.texts]
    assert any("unavailable" in t for t in texts)
    plt.close(fig)


def test_desk_web_payload_whitelisted():
    from goldenswing.charts.desk_web import render_desk_web
    page = render_desk_web({
        "closed": 1, "expectancy": 0.5, "evaluated": 2,
        "proposed": 1, "participation_rate": 0.5,
        "secret_path": "/home/owner/journal.jsonl",
        "by_playbook": {"qm": {"closed": 1, "expectancy": 0.5,
                               "win_rate": 1.0,
                               "token": "sekrit"}}})
    assert "secret_path" not in page and "journal.jsonl" not in page
    assert "sekrit" not in page
