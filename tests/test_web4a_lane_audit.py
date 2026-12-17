"""Web4 slice A audit: terminal degenerate fail-closed.

Probes that failed on base e2c0ded: descending frame drew its
oldest bars as live, blank overlays re-enabled defaults, future
studies leaked into historical views, TRACE/unknown methods got
stdlib's HTML 501 echo, divergence rows rode whole/unbounded,
NaN/duplicate-key JSON was accepted, IPv6 bind died, surrogate
instrument 500'd the page.
"""
import http.client
import json
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest


def _frame(n=600):
    idx = pd.date_range("2026-12-01", periods=n, freq="1h", tz="UTC")
    close = [3700.0 + i for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close}, index=idx)


class _Provider:
    def __init__(self, frame=None, studies=None, divergences=None):
        self._frame = _frame() if frame is None else frame
        self._studies = studies
        self._divergences = divergences
        self.resolve_calls = []

    def frames(self, tf):
        return self._frame

    def studies(self):
        return self._studies

    def status(self):
        return {"server_time": "2026-12-14T12:00:00+00:00",
                "market_open": True, "tfs": {}}

    def divergences(self):
        return self._divergences

    def divergence_resolve(self, headers, body):
        self.resolve_calls.append((headers, body))
        return 200, {"status": "resolved"}


@pytest.fixture()
def server():
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(), port=0)
    srv.start()
    yield srv
    srv.stop()


def _req(srv, method, path, raw=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    conn.request(method, path, body=raw, headers=headers or {})
    resp = conn.getresponse()
    data = resp.read()
    hdrs = dict(resp.getheaders())
    conn.close()
    return resp.status, hdrs, data


def _json(srv, method, path, **kw):
    code, _hdrs, data = _req(srv, method, path, **kw)
    return code, json.loads(data) if data else {}


# --- bars: newest window regardless of frame order ------------------
def test_descending_and_shuffled_frames_draw_newest():
    from goldenswing.charts.terminal_server import bars_to_rows
    # Closed past bars: the raw fixture ended 2026-12-26, so
    # future bars (chart6c: not the live edge) shrank the
    # window as the wall clock approached — a time bomb.
    frame = _frame()
    frame.index = frame.index - pd.Timedelta(days=60)
    for variant in (frame, frame.iloc[::-1],
                    frame.sample(frac=1.0, random_state=7)):
        rows = bars_to_rows(variant)
        assert len(rows) == 500
        assert rows[-1][0] == frame.index[-1].isoformat()
        assert [r[0] for r in rows] == sorted(r[0] for r in rows)
    # Cap after cleaning (battery44): a future tail fills the
    # window from older valid bars, never shrinks it.
    tailed = frame.copy()
    tailed.index = list(frame.index[:500]) + list(
        pd.date_range("2027-06-01", periods=100, freq="1h",
                      tz="UTC"))
    rows = bars_to_rows(tailed)
    assert len(rows) == 500
    assert rows[-1][0] == frame.index[499].isoformat()


def test_same_instant_two_offsets_is_one_bar():
    from goldenswing.charts.terminal_server import bars_to_rows
    idx = pd.Index([
        datetime(2026, 12, 1, 12, tzinfo=timezone(timedelta(hours=2))),
        datetime(2026, 12, 1, 10, tzinfo=timezone.utc),
        datetime(2026, 12, 1, 11, tzinfo=timezone.utc)])
    frame = pd.DataFrame(
        {"open": [1.0, 1.0, 3.0], "high": [2.0, 2.0, 4.0],
         "low": [0.5, 0.5, 2.5], "close": [1.5, 1.5, 3.5]},
        index=idx)
    rows = bars_to_rows(frame)
    assert len(rows) == 2  # same instant, same bar: one bar
    assert rows[0][1] == 1.0
    # Conflicting reads of one instant poison it (web7b
    # contradictory twin): neither spelling is the bar.
    clash = pd.DataFrame(
        {"open": [1.0, 2.0, 3.0], "high": [2.0, 3.0, 4.0],
         "low": [0.5, 1.5, 2.5], "close": [1.5, 2.5, 3.5]},
        index=idx)
    assert len(bars_to_rows(clash)) == 1


# --- query strictness ------------------------------------------------
def test_blank_overlays_means_none_not_default(server):
    code, payload = _json(server, "GET", "/api/frames?tf=H1&overlays=")
    assert code == 200
    assert payload["structure"]["session_levels"] == []
    assert payload["structure"]["expected_path"] is None
    code, payload = _json(server, "GET", "/api/frames?tf=H1")
    assert code == 200  # absent still defaults


@pytest.mark.parametrize("path", [
    "/api/frames?tf=H1&tf=M5",
    "/api/frames?tf=H1&before=2026-12-10&before=2026-12-11",
    "/api/frames?tf=H1&overlays=all&overlays=swings",
    "/api/frames?tf=",
    "/api/frames?tf=H1&before=",
    "/api/frames?tf=H1&before=9999-01-01",
    "/api/frames?tf=H1&overlays=banana",
])
def test_degenerate_query_is_400_without_reflection(server, path):
    code, _hdrs, data = _req(server, "GET", path)
    assert code == 400
    assert b"banana" not in data and b"9999" not in data


def test_unknown_tf_junk_not_reflected(server):
    code, _hdrs, data = _req(server, "GET", "/api/frames?tf=" + "A" * 500)
    assert code == 400
    assert b"AAAA" not in data


def test_absolute_form_target_refused(server):
    code, _hdrs, _data = _req(
        server, "GET", "http://127.0.0.1/api/status")
    assert code == 400


# --- methods / error shape -------------------------------------------
@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "HEAD",
                                    "OPTIONS", "TRACE", "CONNECT"])
def test_write_shaped_methods_405_with_allow(server, method):
    code, hdrs, data = _req(server, method, "/")
    assert code == 405
    assert hdrs.get("Allow") == "GET, POST"
    if method != "HEAD":
        assert json.loads(data)["error"]


def test_unknown_method_generic_json_no_echo(server):
    code, hdrs, data = _req(server, "BREW", "/secret-path")
    assert code == 501
    assert hdrs["Content-Type"] == "application/json"
    assert b"secret-path" not in data and b"BREW" not in data
    assert hdrs["X-Content-Type-Options"] == "nosniff"


def test_duplicate_host_and_length_refused(server):
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    conn.putrequest("GET", "/api/status", skip_host=True)
    conn.putheader("Host", "127.0.0.1")
    conn.putheader("Host", "127.0.0.1")
    conn.endheaders()
    resp = conn.getresponse()
    resp.read()
    conn.close()
    assert resp.status == 400


# --- historical studies: no future information ------------------------
def _studies_server(studies):
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(studies=studies), port=0)
    srv.start()
    return srv


def test_future_studies_dropped_from_historical_view():
    srv = _studies_server(
        {"signal": "sig", "signal_time": "2026-12-20T00:00:00+00:00",
         "zone": {"top": 3800.0, "bottom": 3700.0},
         "nearby": [], "fib": None})
    try:
        code, payload = _json(
            srv, "GET", "/api/frames?tf=H1&before=2026-12-10T00:00:00Z")
        assert code == 200 and payload["studies"] is None
        code, payload = _json(srv, "GET", "/api/frames?tf=H1")
        assert payload["studies"]["signal"] == "sig"  # live keeps it
    finally:
        srv.stop()


def test_past_studies_kept_in_historical_view():
    srv = _studies_server(
        {"signal": "sig", "signal_time": "2026-12-05T00:00:00+00:00",
         "zone": None, "nearby": [], "fib": None})
    try:
        _code, payload = _json(
            srv, "GET", "/api/frames?tf=H1&before=2026-12-10T00:00:00Z")
        assert payload["studies"]["signal"] == "sig"
    finally:
        srv.stop()


# --- divergences: whitelist, cap, named truncation --------------------
def test_divergence_rows_whitelisted_and_capped():
    from goldenswing.charts.terminal_server import TerminalServer
    rows = [{"trade_id": "t0", "divergence_seq": 0, "event": "e",
             "note": "n" * 5000, "detected_at": "2026-12-01",
             "journal_path": "/secret", "token": "abc"}]
    rows += [{"trade_id": f"t{i}", "divergence_seq": i}
             for i in range(1, 2000)]
    srv = TerminalServer(_Provider(divergences=rows), port=0)
    srv.start()
    try:
        code, payload = _json(srv, "GET", "/api/divergences")
        assert code == 200
        assert payload["total"] == 2000
        assert payload["truncated"] is True
        assert len(payload["divergences"]) == 500
        first = payload["divergences"][0]
        assert set(first) == {"trade_id", "divergence_seq", "event",
                              "note", "detected_at"}
        assert len(first["note"]) <= 512
    finally:
        srv.stop()


@pytest.mark.parametrize("rows", [
    [{"trade_id": "t"}],                       # missing seq
    [{"divergence_seq": 1}],                   # missing trade
    [{"trade_id": "t", "divergence_seq": True}],
    ["junk"],
    "junk",
])
def test_corrupt_divergence_rows_500_never_hidden(rows):
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(divergences=rows), port=0)
    srv.start()
    try:
        code, _payload = _json(srv, "GET", "/api/divergences")
        assert code == 500
    finally:
        srv.stop()


# --- POST body strictness ---------------------------------------------
@pytest.mark.parametrize("raw,headers", [
    ('{"x": NaN}', {"Content-Type": "application/json"}),
    ('{"x": Infinity}', {"Content-Type": "application/json"}),
    ('{"x": 1, "x": 2}', {"Content-Type": "application/json"}),
    ('[' * 500 + ']' * 500, {"Content-Type": "application/json"}),
    ('{"x": 1}', {"Content-Type": "application/x-www-form-urlencoded"}),
    ('{"x": 1}', {"Content-Type": "text/plain"}),
])
def test_resolve_rejects_junk_json(server, raw, headers):
    code, _payload = _json(server, "POST", "/api/divergences/resolve",
                           raw=raw, headers=headers)
    assert code in (400, 415)


def test_resolve_duplicate_authorization_refused(server):
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    body = '{"x": 1}'
    conn.putrequest("POST", "/api/divergences/resolve")
    conn.putheader("Authorization", "Bearer one")
    conn.putheader("Authorization", "Bearer two")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", str(len(body)))
    conn.endheaders(body.encode())
    resp = conn.getresponse()
    resp.read()
    conn.close()
    assert resp.status == 400


def test_resolve_valid_json_still_reaches_hook(server):
    code, payload = _json(
        server, "POST", "/api/divergences/resolve",
        raw='{"trade_id": "t", "divergence_seq": 1}',
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Authorization": "Bearer x"})
    assert code == 200 and payload["status"] == "resolved"


# --- structure / status payload bounds --------------------------------
def test_filter_structure_whitelists_and_bounds():
    from goldenswing.charts.terminal_server import filter_structure
    out = filter_structure(
        {"secret": "/path", "huge": 10 ** 5000, "as_of": "x" * 500,
         "bars": -3,
         "swings": [{"bar": 0, "label": "y" * 5000, "price": 1e30}]},
        {"swings"})
    assert "secret" not in out and "huge" not in out
    assert len(out["as_of"]) <= 64 and out["bars"] == 0
    assert len(out["swings"][0]["label"]) <= 256
    assert out["swings"][0]["price"] is None  # absurd magnitude absent
    json.dumps(out)  # strict-serializable, no digit-limit crash


def test_compute_status_junk_server_time_absent():
    from goldenswing.charts.terminal_server import compute_status
    for junk in (123, float("nan"), "x" * 5000, "not-a-time", None):
        out = compute_status(server_time=junk, market_open=True,
                             last_bars={})
        assert out["server_time"] == ""
    # A real stamp near now stands; charts5's plausibility
    # window (|server_time - now| <= 3600) names a stamp days
    # off the wall clock corrupt/absent, never a live server
    # time — the old fixed-date fixture was a time bomb.
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    out = compute_status(server_time=stamp,
                         market_open=True, last_bars={})
    assert out["server_time"] == stamp
    stale = (now - timedelta(days=2)).isoformat()
    out = compute_status(server_time=stale,
                         market_open=True, last_bars={})
    assert out["server_time"] == ""


# --- bind / instrument --------------------------------------------------
def test_ipv6_loopback_binds_and_serves():
    from goldenswing.charts.terminal_server import TerminalServer
    try:
        srv = TerminalServer(_Provider(), host="::1", port=0)
    except OSError:
        pytest.skip("no IPv6 loopback on this box")
    srv.start()
    try:
        conn = http.client.HTTPConnection("::1", srv.port, timeout=5)
        conn.request("GET", "/api/status")
        resp = conn.getresponse()
        assert resp.status == 200
        resp.read()
        conn.close()
    finally:
        srv.stop()


@pytest.mark.parametrize("host", ["", "  ", "a b", "host/path",
                                  "x" * 300, None, 123])
def test_junk_host_rejected(host):
    from goldenswing.charts.terminal_server import TerminalServer
    with pytest.raises(ValueError):
        TerminalServer(_Provider(), host=host, port=0)


def test_surrogate_huge_instrument_page_serves():
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import TerminalServer
    page = build_terminal_page(instrument="X" * 5000 + "\ud800<script>")
    page.encode("utf-8")  # must not raise
    assert "<script>" not in page.split("Terminal ·")[1].split("</span>")[0]
    srv = TerminalServer(_Provider(), port=0,
                         instrument="X" * 5000 + "\ud800")
    srv.start()
    try:
        code, _hdrs, data = _req(srv, "GET", "/")
        assert code == 200 and len(data) < 40000
        code, payload = _json(srv, "GET", "/api/status")
        assert len(payload["instrument"]) <= 32
    finally:
        srv.stop()


# --- page JS guards -----------------------------------------------------
def test_page_js_stale_and_race_guards():
    from goldenswing.charts.terminal import build_terminal_page
    page = build_terminal_page()
    assert "loadSeq" in page            # out-of-order response guard
    assert "AbortController" in page    # fetch timeout
    assert "cleanBars" in page          # junk bars filtered
    assert "market_open!==true" in page
    assert "s.age_s<0" in page          # future bar never LIVE
    assert "cannot reach the engine" in page  # poll failure named
    assert "autocomplete='off'" in page  # dashboard token not saved
    # charts5: a malformed divergences payload is unknown,
    # never all-clear — the old arr(d.divergences) leniency
    # filtered junk to an empty banner hiding live rows.
    assert "!Array.isArray(d.divergences)" in page
    assert "malformed divergences payload" in page
    assert "divergence status unknown" in page
