"""Web5 slice A audit: terminal/server degenerate fail-closed.

Probes that failed on base c9007eb: an absent/negative/NaN profit
factor read as "no losing trade" and earned TAKE, expectancy was
judged on the claimed (tolerance-inflated) number not total/n,
duplicate and respelled-time candidates each counted as a trade
in model AND page, a descending frame's oldest close was the
hub's "last price" beside the newest timestamp, role_page passed
junk cfg (null prices, a secret key) whole into the page, the
terminal's bounded payload branched exponentially on a cyclic
dict and crashed on a huge-int key, safe_json key truncation
silently overwrote entries, export glob picked an arbitrary
(possibly stale/symlinked/FIFO) CSV, and the page write followed
symlinks.
"""
import http.client
import json
import os
import re
import socket
from datetime import datetime, timezone

import pandas as pd
import pytest


def _cand(**kw):
    row = {"bar": 1, "time": "2026-01-01T00:00:00+00:00",
           "entry": 4000.0, "stop": 3990.0, "target": 4020.0,
           "atr": 5.0, "r": 2.0, "reason": "target", "hold": 3}
    row.update(kw)
    return row


def _frame(n=30, start="2026-01-01"):
    idx = pd.date_range(start, periods=n, freq="1h", tz="UTC")
    close = [4000.5 + i for i in range(n)]
    return pd.DataFrame(
        {"open": [c - 0.5 for c in close],
         "high": [c + 0.5 for c in close],
         "low": [c - 1.5 for c in close], "close": close},
        index=idx)


# --- signal_web verdict: derived numbers, honest PF -----------------
@pytest.mark.parametrize("pf", [None, -5.0, float("nan"), "junk"])
def test_absent_or_junk_pf_is_not_no_losing_trade(pf):
    from goldenswing.charts.signal_web import build_signal_web_page
    model = {"verdict": "TAKE", "summary": {
        "n": 10, "wins": 5, "expectancy": 0.5, "total_r": 5.0,
        "win_rate": 0.5, "profit_factor": pf}}
    assert "verdict take" not in build_signal_web_page(model)


def test_all_winners_pf_absent_still_takes():
    from goldenswing.charts.signal_web import build_signal_web_page
    # The book beneath the summary (chart6b: a summary alone
    # never mints TAKE, however clean its PF arithmetic).
    cands = [_cand(bar=i, time=f"2026-01-{i + 1:02d}T00:00:00+00:00",
                   entry=4000.0 + i, stop=3990.0 + i,
                   target=4020.0 + i) for i in range(10)]
    model = {"verdict": "TAKE",
             "as_of": "2026-02-01T00:00:00+00:00",
             "summary": {
                 "n": 10, "wins": 10, "expectancy": 2.0,
                 "total_r": 20.0, "win_rate": 1.0,
                 "profit_factor": None},
             "groups": [{"code": "target", "count": 10,
                         "total_r": 20.0, "candidates": cands}],
             "r_sequence": [2.0] * 10}
    assert "verdict take" in build_signal_web_page(model)


def test_expectancy_judged_on_total_not_claim():
    from goldenswing.charts.signal_web import build_signal_web_page
    # True expectancy 0.49; claimed 0.50 sits inside the old
    # consistency tolerance and earned TAKE.
    model = {"verdict": "TAKE", "summary": {
        "n": 100, "wins": 60, "expectancy": 0.5, "total_r": 49.0,
        "win_rate": 0.6, "profit_factor": 2.0}}
    assert "verdict take" not in build_signal_web_page(model)


def test_duplicate_candidates_are_one_trade_model_and_page():
    from goldenswing.charts.signal_web import (
        build_signal_web_model,
        build_signal_web_page,
    )
    rows = []
    for i in range(10):  # same trade, respelled instant + bar
        rows.append(_cand(
            bar=i, time="2026-01-01T00:00:00Z" if i % 2
            else "2026-01-01T01:00:00+01:00"))
    model = build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] == 1
    assert model["verdict"] == "HOLD"
    forged = {"verdict": "TAKE", "summary": {
        "n": 10, "wins": 10, "expectancy": 2.0, "total_r": 20.0,
        "win_rate": 1.0, "profit_factor": None},
        "groups": [{"code": "target", "count": 10,
                    "total_r": 20.0,
                    "candidates": [dict(_cand()) for _ in range(10)]}]}
    page = build_signal_web_page(forged)
    assert "verdict take" not in page


def test_r_sequence_and_candidate_count_not_forgeable():
    from goldenswing.charts.signal_web import build_signal_web_page
    model = {"verdict": "HOLD", "candidate_count": 10_000_000,
             "summary": {"n": 0, "wins": 0, "expectancy": 0.0,
                         "total_r": 0.0, "win_rate": 0.0,
                         "profit_factor": None},
             "r_sequence": [100.0] * 50, "groups": []}
    page = build_signal_web_page(model)
    assert "10000000" not in page
    embedded = json.loads(re.search(
        r'id="sw-model">(.*?)</script>', page, re.DOTALL).group(1))
    assert embedded["r_sequence"] == []
    assert embedded["candidate_count"] == 0


def test_ancient_candidate_time_is_corrupt():
    from goldenswing.charts.signal_web import build_signal_web_model
    rows = [_cand(time="0001-01-01T00:00:00+00:00", bar=i)
            for i in range(3)]
    model = build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] == 0


# --- signal_web frames: order, last price, as_of --------------------
def test_descending_frame_hub_last_price_is_newest():
    from goldenswing.charts.signal_web import build_signal_web_model
    frame = _frame()
    for variant in (frame, frame.iloc[::-1],
                    frame.sample(frac=1.0, random_state=3)):
        model = build_signal_web_model(
            frames={"H1": variant}, candidates=[])
        hub = model["hub"][0]
        assert hub["available"] is True
        assert hub["last_close"] == frame["close"].iloc[-1]
        assert model["h1"]["last_close"] == frame["close"].iloc[-1]
        assert "2026-01-02" in model["as_of"]


def test_corrupt_last_bar_not_last_price():
    from goldenswing.charts.signal_web import build_signal_web_model
    frame = _frame()
    frame.iloc[-1] = [9000.0, 8000.0, 9500.0, 9000.0]  # impossible
    model = build_signal_web_model(frames={"H1": frame},
                                   candidates=[])
    assert model["h1"]["last_close"] == frame["close"].iloc[-2]


# --- export loading / page writing: symlink, FIFO, stale pick -------
def _write_csv(path, close=4000.0):
    idx = pd.date_range("2026-01-01", periods=5, freq="1h", tz="UTC")
    pd.DataFrame(
        {"time": idx, "open": close, "high": close + 1,
         "low": close - 1, "close": close}).to_csv(path, index=False)


def test_export_picks_latest_regular_file_only(tmp_path):
    from goldenswing.charts.signal_web import load_export_frames
    _write_csv(tmp_path / "mt5-H1-20250101-20251231.csv", 3000.0)
    _write_csv(tmp_path / "mt5-H1-20260101-20261231.csv", 4000.0)
    frames = load_export_frames(tmp_path)
    assert frames["H1"]["close"].iloc[0] == 4000.0


def test_export_symlink_and_fifo_refused(tmp_path):
    from goldenswing.charts.signal_web import load_export_frames
    real = tmp_path / "real.csv"
    _write_csv(real)
    os.symlink(real, tmp_path / "mt5-H1-20260101-20261231.csv")
    os.mkfifo(tmp_path / "mt5-M5-20260101-20261231.csv")
    frames = load_export_frames(tmp_path)  # must not hang/read link
    assert "H1" not in frames and "M5" not in frames


def test_page_write_refuses_symlink_and_fifo(tmp_path):
    from goldenswing.charts.signal_web import _write_page
    target = tmp_path / "victim.txt"
    target.write_text("keep me", encoding="utf-8")
    link = tmp_path / "page.html"
    os.symlink(target, link)
    with pytest.raises((ValueError, OSError)):
        _write_page(link, "<html>new</html>")
    assert target.read_text(encoding="utf-8") == "keep me"
    fifo = tmp_path / "fifo.html"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        _write_page(fifo, "<html>new</html>")
    out = tmp_path / "sub" / "page.html"
    _write_page(out, "<html>ok</html>")
    assert out.read_text(encoding="utf-8") == "<html>ok</html>"


# --- tv_page: cfg whitelist, direction, crop ------------------------
def test_role_page_cfg_whitelisted_and_cleaned():
    from goldenswing.charts.tv_page import role_page
    cfg = {"bars": [], "secret": "TOKEN123",
           "lines": [{"price": None, "color": "red", "title": "x"},
                     {"price": 4000.0, "color": "#123456",
                      "title": "ENTRY", "width": 2, "style": 0,
                      "evil": "y"}],
           "markers": [{"time": None, "position": "aboveBar"},
                       {"time": 1767225600, "position": "aboveBar",
                        "shape": "circle", "color": "#111111",
                        "text": "FILL", "size": 1.0}],
           "volume": [{"time": None, "value": None}],
           "lineSeries": [{"points": [
               {"time": 1767229200, "value": 4001.0},
               {"time": 1767225600, "value": None},
               {"time": 1767225600, "value": 4000.0}],
               "color": "#111111", "width": 2}],
           "bands": [{"top": None, "bottom": "x", "fill": "red"}],
           "priceRange": [None, "x"],
           "header": {"role": "A", "secret": "TOKEN123"},
           "ledger": []}
    page = role_page(cfg, instrument="XAUUSD", playbook="p",
                     score_line="", tf_label="H1")
    assert "TOKEN123" not in page
    embedded = json.loads(re.search(
        r'id="chart-cfg"[^>]*>(.*?)</script>', page, re.DOTALL).group(1))
    assert [ln["price"] for ln in embedded["lines"]] == [4000.0]
    assert len(embedded["markers"]) == 1
    assert embedded["volume"] in (None, [])
    assert embedded["bands"] == []
    assert embedded["priceRange"] is None
    pts = embedded["lineSeries"][0]["points"]
    assert [p["time"] for p in pts] == sorted(p["time"] for p in pts)
    assert all(isinstance(p["value"], float) for p in pts)


def test_role_page_empty_instrument_not_invented():
    from goldenswing.charts.tv_page import unavailable_page
    page = unavailable_page(instrument="", playbook="", score_line="",
                            role_title="A", tf_label="H1")
    assert "XAUUSD" not in page
    assert "unknown" in page


def test_price_range_ignores_corrupt_bar():
    from goldenswing.charts.tv_page import _price_range
    frame = _frame()
    frame.iloc[5] = [4000.0, 1e9, 1.0, 4000.0]  # impossible span
    rng = _price_range(frame, [4005.0])
    assert rng is not None and rng[1] < 5000.0 and rng[0] > 3000.0


# --- terminal_server payload bounds ---------------------------------
def test_bounded_payload_branching_and_huge_key():
    from goldenswing.charts.terminal_server import _bounded_payload
    cyclic = {}
    for i in range(16):
        cyclic[f"k{i}"] = cyclic
    out = _bounded_payload(cyclic)  # bounded work, returns promptly
    assert isinstance(out, dict)
    assert _bounded_payload({10 ** 5000: "x", "ok": 1}) == {"ok": 1}
    # Truncated-key collision: web10a poisoned both spellings
    # (first-wins hid the conflicting second claim); neither
    # value rides, never a silent overwrite or a kept first.
    out = _bounded_payload({"a" * 100 + "1": "first",
                            "a" * 100 + "2": "second"})
    assert list(out.values()) == []


def test_safe_json_key_collision_first_wins():
    from goldenswing.charts.safe_json import dumps_strict
    out = json.loads(dumps_strict({"1": "str", 1: "int"}))
    assert out == {"1": "str"}
    k1, k2 = "a" * 600 + "1", "a" * 600 + "2"
    out = json.loads(dumps_strict({k1: "first", k2: "second"}))
    assert list(out.values()) == ["first"]


def test_clean_studies_vocab_and_stamp():
    from goldenswing.charts.terminal_server import _clean_studies
    out = _clean_studies({
        "signal": "sig\x00\x1b[31m", "signal_time": "not-a-time",
        "nearby": [{"level": 4000.0, "side": "support",
                    "tier": "MAJOR"},
                   {"level": 4010.0, "side": "<script>",
                    "tier": "HUGE"}]})
    assert "\x00" not in out["signal"] and "\x1b" not in out["signal"]
    assert out["signal_time"] is None
    assert out["nearby"][0]["side"] == "support"
    assert out["nearby"][1]["side"] == ""
    assert out["nearby"][1]["tier"] == ""


def test_clean_divergences_identity_and_seq_bounds():
    from goldenswing.charts.terminal_server import _clean_divergences
    assert _clean_divergences([{
        "trade_id": " t1 ", "divergence_seq": 1}]) is None
    assert _clean_divergences([{
        "trade_id": "t1", "divergence_seq": 10 ** 30}]) is None
    assert _clean_divergences([{
        "trade_id": "t\x001", "divergence_seq": 1}]) is None
    out = _clean_divergences([{
        "trade_id": "t1", "divergence_seq": 1,
        "note": "a\x00b\x1bc", "event": "ev\x00"}])
    assert out["divergences"][0]["note"] == "a b c"
    assert "\x00" not in out["divergences"][0]["event"]


# --- terminal server composed HTTP ----------------------------------
class _Provider:
    def __init__(self, frame=None):
        self._frame = _frame(60) if frame is None else frame
        self.resolve_calls = []

    def frames(self, tf):
        return self._frame

    def studies(self):
        return None

    def status(self):
        return {"server_time": "2026-01-02T12:00:00+00:00",
                "market_open": True, "tfs": {}}

    def divergences(self):
        return []

    def divergence_resolve(self, headers, body):
        self.resolve_calls.append(body)
        return 200, {"status": "resolved"}


@pytest.fixture()
def server():
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(), port=0)
    srv.start()
    yield srv
    srv.stop()


def _raw(srv, payload: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", srv.port),
                                  timeout=5) as sock:
        sock.sendall(payload)
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
    return b"".join(chunks)


def test_negative_content_length_get_closes(server):
    resp = _raw(server, (
        b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Content-Length: -5\r\n\r\n"
        b"GET /api/divergences HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"))
    # One response only: the smuggled second request is not served.
    assert resp.count(b"HTTP/1.1") == 1
    assert b"Connection: close" in resp or resp.count(b"{") == 1


def test_resolve_identity_junk_never_reaches_hook(server):
    for body in (
            {"trade_id": " t1 ", "divergence_seq": 1,
             "reason": "done", "idempotency_key": "k1"},
            {"trade_id": "t\x001", "divergence_seq": 1,
             "reason": "done", "idempotency_key": "k1"},
            {"trade_id": "t1", "divergence_seq": 1,
             "reason": "done", "idempotency_key": " k1 "}):
        raw = json.dumps(body).encode()
        conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                          timeout=5)
        conn.request("POST", "/api/divergences/resolve", body=raw,
                     headers={"Content-Type": "application/json",
                              "Authorization": "Bearer tok"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        assert resp.status == 400, body
    # Valid clearance still reaches the hook.
    raw = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                      "reason": "done",
                      "idempotency_key": "k1"}).encode()
    conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                      timeout=5)
    conn.request("POST", "/api/divergences/resolve", body=raw,
                 headers={"Content-Type": "application/json",
                          "Authorization": "Bearer tok"})
    resp = conn.getresponse()
    resp.read()
    conn.close()
    assert resp.status == 200


def test_mtf_payload_whitelisted(server, monkeypatch):
    import goldenswing.charts.terminal_server as ts
    monkeypatch.setattr(ts, "mtf_state", lambda frame, tf: {
        "tf": "FORGED", "available": True, "trend": "up",
        "regime": "normal", "bars": 60, "secret": "TOKEN123",
        "last_swing": {"price": 1.0, "secret": "TOKEN123"}})
    conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                      timeout=5)
    conn.request("GET", "/api/mtf")
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    assert resp.status == 200
    assert b"TOKEN123" not in data
    payload = json.loads(data)
    assert payload["tfs"]["H1"]["tf"] == "H1"
    assert payload["tfs"]["H1"]["trend"] == "up"


def test_before_slices_tz_aware_frame(server):
    # Page sends naive datetime-local; provider frame is tz-aware.
    conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                      timeout=5)
    conn.request("GET", "/api/frames?tf=H1&before=2026-01-02T00:00")
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    assert resp.status == 200
    payload = json.loads(data)
    assert payload["bars"]
    assert payload["bars"][-1][0] <= "2026-01-02T00:00:00+00:00"


def test_terminal_js_historical_and_type_guards():
    from goldenswing.charts.terminal import build_terminal_page
    page = build_terminal_page()
    assert "HISTORICAL" in page
    assert "typeof s.age_s!=='number'" in page
    assert "s.available!==true" in page
    assert "d.tf!==t" in page


def test_compute_status_future_server_time_absent():
    from goldenswing.charts.terminal_server import compute_status
    now = datetime(2026, 1, 2, tzinfo=timezone.utc)
    out = compute_status(server_time="2030-01-01T00:00:00+00:00",
                         market_open=True, last_bars={}, now=now)
    assert out["server_time"] == ""


def test_context_junk_items_degrade_not_unavailable():
    from types import SimpleNamespace as NS

    from goldenswing.charts.tv_page import build_role_pages
    frame = _frame(60)
    lc = NS(entry_zone=None, entry_ref=4010.0, fill_price=None,
            initial_broker_stop=None, structural_stop=3990.0,
            targets=[4030.0], exit_price=None, fill_ts=None,
            stop_events=[], partials=[], direction=0,
            state="planned", ticket=None, volume=None,
            exit_ts=None, exit_reason="",
            current_broker_stop=None)
    ctx = NS(
        zones=[NS(direction=0, kind="FVG", created_bar=10,
                  top="x", bottom=3990.0, age_bars=3)],
        pools=[("x", "above", 2)], htf_levels=[(4020.0, "H4",
                                                "MAJOR")],
        swings=[(5, 4005.0, "HH")],
        structure_event={"bar": 20, "direction": 0,
                         "level": 4020.0, "kind": "BOS",
                         "age_bars": 2},
        trigger="", bias_d1="x", bias_h4=1, studies=())
    workspace = {
        "session_levels": [{"high": "x"}],
        "session_range": {"prior": {"top": "x"}},
        "expected_path": {
            "points": [{"ts": "2026-01-02T00:00:00+00:00",
                        "price": 4000.0}],
            "target_label": "prior low", "target_price": 3990.0}}
    pages = build_role_pages(
        frames={"H1": frame, "M15": frame}, lifecycle=lc,
        context=ctx, workspace=workspace)
    assert "unavailable" not in pages[1]
    embedded = json.loads(re.search(
        r'id="chart-cfg"[^>]*>(.*?)</script>', pages[1],
        re.DOTALL).group(1))
    # Expected path points are epoch seconds LWC can draw.
    path_series = [s for s in embedded["lineSeries"]
                   if s["points"]]
    assert path_series
    assert all(isinstance(pt["time"], int)
               for s in path_series for pt in s["points"])


def test_forged_evidence_never_renders_or_embeds():
    from goldenswing.charts.signal_web import build_signal_web_page
    page = build_signal_web_page({"evidence": {
        "secret": "TOKEN123", "verdict_line": "forged verdict",
        "groups": [], "census": []}})
    assert "TOKEN123" not in page
    assert "forged verdict" not in page
