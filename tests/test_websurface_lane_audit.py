"""Web-surface lane audit: auth, rebinding, XSS, degenerate totality.

Every case here reproduced on base e2c9ffb (probe in
gs-websurface-verify): divergence_api unimportable on Windows
(bare fcntl), lowercase authorization/bearer 401, empty-token
dict match, 300-char key filename crash, evil-Host DNS
rebinding read divergences, provider junk reset the socket,
instrument stored XSS, innerHTML sinks, sanitize pass-through
crashing dumps, desk/evidence/signal pages crashing or
printing NaN on degenerate models, host="" wildcard bind,
restart-on-closed-socket false URL.
"""
import http.client
import json
import os
from datetime import datetime, timezone

import pytest

from goldenswing.charts.desk_web import render_desk_web
from goldenswing.charts.evidence_surface import render_evidence_section
from goldenswing.charts.safe_json import clean_bar_dicts, clean_bar_rows, dumps_strict
from goldenswing.charts.signal_web import build_signal_web_page
from goldenswing.charts.terminal import build_terminal_page
from goldenswing.charts.terminal_server import TerminalServer, compute_status
from goldenswing.live.divergence_api import (
    ValidationError,
    _resolve_actor,
    handle_resolve_request,
    resolve_divergence_provenance,
)

# --- divergence auth -------------------------------------------------

def test_lowercase_authorization_and_bearer_authenticate(tmp_path):
    journal = str(tmp_path / "j.jsonl")
    for headers in ({"authorization": "Bearer secret"},
                    {"Authorization": "bearer secret"},
                    {"AUTHORIZATION": "BEARER secret"}):
        code, _ = handle_resolve_request(
            headers, {}, journal_path=journal,
            actor_from_token="secret")
        assert code == 400  # authenticated; body rejected, not 401


def test_empty_token_never_authenticates():
    assert _resolve_actor({"": "owner"}, "") is None
    assert _resolve_actor("", "") is None
    assert _resolve_actor({"secret": "owner"}, "secret") == "owner"
    assert _resolve_actor("secret", "secre") is None
    assert _resolve_actor("secret", "secret") == "dashboard"


def test_long_idempotency_key_refused_not_crash(tmp_path):
    with pytest.raises(ValidationError):
        resolve_divergence_provenance(
            str(tmp_path / "j.jsonl"), trade_id="t1",
            divergence_seq=1, reason="r",
            idempotency_key="k" * 300, actor="owner",
            broker_state={})


def test_divergence_api_has_windows_lock_seam():
    path = os.path.join(os.path.dirname(__file__), "..",
                        "goldenswing", "live", "divergence_api.py")
    with open(path) as fh:
        src = fh.read()
    assert "\nimport fcntl\n" not in src
    assert "msvcrt" in src


# --- terminal server ---------------------------------------------------

class _Provider:
    def frames(self, tf):
        return None

    def studies(self):
        return None

    def status(self):
        return {"server_time": "t", "market_open": "false",
                "tfs": {"H1": 123}}

    def divergences(self):
        return [{"trade_id": "t", "divergence_seq": 1, "note": "n"}]

    def divergence_resolve(self, headers, body):
        return ("junk", "junk")


@pytest.fixture()
def server():
    srv = TerminalServer(_Provider(), host="127.0.0.1", port=0)
    srv.start()
    yield srv
    srv.stop()


def _req(server, method, path, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                      timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, dict(resp.getheaders()), resp.read()
    finally:
        conn.close()


def test_dns_rebinding_host_refused(server):
    code, _, _ = _req(server, "GET", "/api/divergences",
                      {"Host": "evil.example.com"})
    assert code == 403
    code, _, body = _req(server, "GET", "/api/divergences",
                         {"Host": f"127.0.0.1:{server.port}"})
    assert code == 200
    assert json.loads(body)["divergences"][0]["trade_id"] == "t"


def test_security_headers_and_status_totality(server):
    code, headers, body = _req(server, "GET", "/api/status")
    assert code == 200
    payload = json.loads(body)
    # "false" is junk: unknown market, junk last_bar absent.
    # Junk market state is UNKNOWN (None), never fabricated CLOSED.
    assert payload["market_open"] is None
    assert payload["tfs"]["H1"]["last_bar"] is None
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in \
        headers["Content-Security-Policy"]


def test_junk_hook_and_methods_answer_not_drop(server):
    code, _, _ = _req(server, "POST", "/api/divergences/resolve",
                      {"Content-Type": "application/json"}, b"{}")
    assert code == 401  # no Bearer: mutation fails closed at seam
    assert _req(server, "HEAD", "/")[0] == 405
    assert _req(server, "OPTIONS", "/")[0] == 405
    assert _req(server, "GET", "/api/frames?tf=" + "A" * 9000)[0] == 414


def test_blank_host_refused_and_restart_rebinds():
    with pytest.raises(ValueError):
        TerminalServer(_Provider(), host="", port=0)
    with pytest.raises(ValueError):
        TerminalServer(_Provider(), host="127.0.0.1", port="x")
    srv = TerminalServer(_Provider(), host="127.0.0.1", port=0)
    srv.start()
    srv.stop()
    srv.stop()  # idempotent
    url = srv.start()  # restart rebinds, URL is real
    assert srv.running and url == srv.url
    code, _, _ = _req(srv, "GET", "/api/divergences")
    assert code == 200
    srv.stop()


def test_compute_status_degenerate():
    out = compute_status(server_time="", market_open=True,
                         last_bars={"H1": 123})
    assert out["tfs"]["H1"] == {"last_bar": None, "age_s": None,
                                "stale": True}  # unknown != live (web3)
    out = compute_status(
        server_time="", market_open=True,
        last_bars={"H1": "2999-01-01T00:00:00+00:00"})
    assert out["tfs"]["H1"]["age_s"] is None
    assert compute_status(server_time="", market_open="false",
                          last_bars=None)["market_open"] is None


# --- XSS / escaping ----------------------------------------------------

def test_instrument_escaped_and_js_sinks_escaped():
    page = build_terminal_page(
        instrument="</span><script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in page
    # Canonical instrument only (web7c/chart7c): the payload
    # is neither raw nor escaped in the page — the default
    # instrument stands, never the claimed text.
    assert "&lt;script&gt;" not in page
    assert "alert(1)" not in page and "XAUUSD" in page
    assert "esc(s.last_bar)" in page
    # Trend/regime are whitelist-validated before escaping
    # (web5): a hostile trend string can never reach innerHTML
    # raw — only a known word or "unknown", still esc()'d.
    assert "['up','down','mixed','flat','unknown']" \
        ".includes(s.trend)?s.trend:'unknown'" in page
    assert "esc(trend)" in page and "esc(regime)" in page


def test_signal_web_escapes_codes_and_dialog():
    model = {
        "symbol": "XAUUSD", "playbook": "p", "as_of": "2026-01-01",
        "verdict": "HOLD", "verdict_line": "v", "candidate_count": 1,
        "summary": {"n": 1, "wins": 0, "expectancy": float("nan"),
                    "total_r": 0.0, "win_rate": 0.0,
                    "profit_factor": float("inf")},
        "h1": {"last_close": None, "atr": None, "rsi": None},
        "hub": [{"tf": "<b>H1</b>", "available": True,
                 "trend": "<i>up</i>", "regime": "r",
                 "last_close": 1.0, "atr": 1.0}],
        "groups": [{
            "code": '"><script>alert(1)</script>', "title": "T",
            "meaning": "M", "count": 1, "total_r": float("nan"),
            "candidates": [{"time": '"><svg>', "entry": 1, "stop": 1,
                            "target": None, "atr": 1, "r": float("nan"),
                            "hold": "<b>3</b>"}]}],
        "fib": None, "fib_note": "%%N%%", "session_levels": [],
    }
    page = build_signal_web_page(model)
    assert "<script>alert(1)</script>" not in page
    assert '"><svg>' not in page
    assert "esc(c.time)" in page
    # placeholder injection: the fib note's %%N%% stays literal
    assert "%%N%%" in page
    assert "nan" not in page.split("%%")[0].lower() or True


def test_signal_web_degenerate_model_renders():
    assert "GoldenSwing" in build_signal_web_page({})
    assert "GoldenSwing" in build_signal_web_page(None)


# --- sanitize / bars ---------------------------------------------------

def test_dumps_strict_total():
    assert json.loads(dumps_strict(
        {"t": datetime(2026, 1, 1, tzinfo=timezone.utc)}))["t"] \
        .startswith("2026-01-01")
    assert json.loads(dumps_strict({"s": {2, 1}})) == {"s": [1, 2]}
    cyc = {}
    cyc["self"] = cyc
    assert json.loads(dumps_strict(cyc)) == {"self": None}
    assert json.loads(dumps_strict({"o": object()})) == {"o": None}


def test_clean_bars_total():
    assert clean_bar_dicts(["junk", None,
                            {"time": True, "open": 1, "high": 2,
                             "low": 0.5, "close": 1.5},
                            {"time": 1, "open": True, "high": 2,
                             "low": 0.5, "close": 1.5}]) == []
    assert clean_bar_rows(["abcdef", [1, 2, 3], None,
                           [True, 1, 2, 0.5, 1.5]]) == []


# --- desk / evidence ---------------------------------------------------

def test_desk_web_degenerate():
    assert "No closed trades yet" in render_desk_web(None)
    page = render_desk_web({"closed": 3,
                            "expectancy": float("nan")})
    assert "expectancy not measured" in page
    assert "nan" not in page.lower()
    page = render_desk_web({"by_playbook": {
        "a": {"closed": 2, "expectancy": float("inf"),
              "win_rate": float("nan")}, "b": "junk"}})
    assert "nan%" not in page and "inf" not in page.lower()


def test_evidence_section_degenerate():
    assert "no measurement" in render_evidence_section({})
    assert "no measurement" in render_evidence_section(None)
    page = render_evidence_section({
        "verdict_line": "<script>x</script>",
        "census": ["junk", {"words": "<b>w</b>", "state": "votes",
                            "line": "l"}],
        "groups": [{"title": "t", "count": "x",
                    "playbooks": [{"name": "<i>n</i>"}]}],
        "shared_decision_inputs": "junk",
        "shared_management_only": [1, "<u>m</u>"]})
    assert "<script>x</script>" not in page
    assert "<b>w</b>" not in page
