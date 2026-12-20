"""Web10 slice A audit: terminal HTTP fail-closed, round 10.

New shapes rounds 2-9 missed (probed RED on base d1f010e):
underscore/plural header twins (Content_Length, Sec-Fetch-Modes)
and proxy-authority headers (Forwarded, X-Forwarded-Host,
X-Original-URL, TE) reached the mutation; a secret dressed as
"password was ..."/"pass word is ..."/bare Basic/auth/jwt rode
_clean_text and a secret-bearing or invisible-format-char
(ZWSP/BOM/tag) clearance reason reached the hook to be
journaled; sensitive-key plurals/synonyms (auths, pass) rode
bounded payloads; a conflicting nearby/fib row past the render
cap was hidden by truncation; truncated-key collisions in
bounded payloads kept the first claim; conflicting duplicate
swings/session-levels both rendered; compound/plural/reversed
claim instruments (LIVE-XAUUSD, TAKENOW, EVIL, live1) printed
as the symbol and the status seam had no claim check at all;
a hook raising BaseException killed the handler thread with
no response and a traceback; an invisible-format error reply
relayed verbatim; a future detected_at rode the banner.
"""
import json
import socket
from datetime import datetime, timedelta, timezone

import pytest

TOKEN = "tok" + "envalue123"
SECRET = "hunter" + "2secretvalue"
BODY = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                   "reason": "checked",
                   "idempotency_key": "k1"}).encode()


class _Provider:
    def __init__(self, hook=None):
        self.hook = hook
        self.resolve_calls = []

    def frames(self, _tf):
        return None

    def studies(self):
        return None

    def status(self):
        return {"server_time": "", "market_open": True, "tfs": {}}

    def divergences(self):
        return [{"trade_id": "t1", "divergence_seq": 1}]

    def divergence_resolve(self, headers, body):
        self.resolve_calls.append(dict(body))
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return 401, {"status": "error", "error": "unauthorized"}
        if self.hook is not None:
            return self.hook(headers, body)
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": "dashboard", "channel": "dashboard"}


@pytest.fixture()
def server():
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(), port=0)
    srv.start()
    yield srv
    srv.stop()


def _raw(port, payload):
    with socket.create_connection(("127.0.0.1", port),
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


def _port(srv):
    return srv._httpd.server_address[1]


def _post(port, extra=b"", body=BODY):
    return _raw(port, (
        b"POST /api/divergences/resolve HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\nContent-Type: application/json\r\n"
        b"Authorization: Bearer " + TOKEN.encode() + b"\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        + extra + b"\r\n" + body))


def _status(raw):
    parts = raw.split(b"\r\n", 1)[0].split(b" ")
    return int(parts[1]) if len(parts) > 1 \
        and parts[1].isdigit() else 0


# --- header twins / proxy authority --------------------------------
@pytest.mark.parametrize("extra", [
    b"Content_Length: 999\r\n",
    b"Authorization_: Bearer evil\r\n",
    b"Transfer_Encoding: chunked\r\n",
    b"Sec-Fetch-Modes: navigate\r\n",
    b"Sec_Fetch_Site: cross-site\r\n",
    b"Origins: https://evil.example\r\n",
    b"TE: chunked\r\n",
    b"Forwarded: host=evil.example;proto=https\r\n",
    b"X-Forwarded-Host: evil.example\r\n",
    b"X-Forwarded-For: 203.0.113.9\r\n",
    b"X-Original-URL: /api/divergences/resolve\r\n",
    b"X-Rewrite-URL: /api/divergences/resolve\r\n",
    b"Connection: keep-alive, content_length\r\n",
])
def test_header_twin_or_proxy_authority_never_mutates(server, extra):
    assert _status(_post(_port(server), extra)) in (400, 403)
    assert server._provider.resolve_calls == []


def test_honest_resolve_still_works(server):
    raw = _post(_port(server),
                b"Sec-Fetch-Site: same-origin\r\n"
                b"Sec-Fetch-Mode: cors\r\nSec-Fetch-Dest: empty\r\n")
    assert _status(raw) == 200
    assert b'"resolved"' in raw


# --- secret dress ---------------------------------------------------
@pytest.mark.parametrize("text", [
    f"password was {SECRET}",
    f"pass word is {SECRET}",
    f"Basic {SECRET}",
    f"auth {SECRET}",
    f"jwt is {SECRET}",
    f"jwt={SECRET}",
    f"the token was {SECRET}",
    f"secret was {SECRET}",
])
def test_secret_dress_never_rides_clean_text(text):
    from goldenswing.charts.terminal_server import _clean_text
    assert SECRET not in (_clean_text(text, 512) or "")


@pytest.mark.parametrize("key", ["auths", "pass", "passes",
                                 "auth_tokens", "sessionkeys"])
def test_sensitive_key_synonym_plural_never_rides(key):
    from goldenswing.charts.terminal_server import _bounded_payload
    assert SECRET not in json.dumps(
        _bounded_payload({key: SECRET, "ok": 1}))


@pytest.mark.parametrize("reason", [
    f"password was {SECRET}",
    f"checked, token={SECRET}",
    "checked\u200bok",
    "checked\ufeffok",
    "checked\U000e0001ok",
    "checked\u00adok",
    "checked\u2060ok",
])
def test_secret_or_invisible_reason_never_reaches_hook(server,
                                                        reason):
    body = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                       "reason": reason,
                       "idempotency_key": "k1"}).encode()
    assert _status(_post(_port(server), body=body)) == 400


# --- truncation hiding dissent / collisions -------------------------
def test_conflict_past_studies_cap_drops_the_claim():
    from goldenswing.charts.terminal_server import _clean_studies
    rows = [{"level": 2600.0 + i, "side": "support",
             "tier": "MAJOR"} for i in range(50)]
    rows.append({"level": 2600.0, "side": "resistance",
                 "tier": "MAJOR"})
    out = _clean_studies({"nearby": rows})
    assert all(r["level"] != 2600.0 for r in out["nearby"])
    levels = [[i / 100, 2600.0 + i] for i in range(20)]
    levels.append([0.0, 9999.0])
    fib = _clean_studies({"fib": {"levels": levels}})["fib"]
    assert all(lv[0] != 0.0 for lv in fib["levels"])


def test_bounded_payload_truncated_key_collision_drops_both():
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({"a" * 64 + "X": "first",
                            "a" * 64 + "Y": "second", "ok": 1})
    assert "first" not in out.values()
    assert "second" not in out.values()
    assert out.get("ok") == 1.0


def test_conflicting_duplicate_structure_rows_drop_claim():
    from goldenswing.charts.terminal_server import filter_structure
    out = filter_structure({
        "swings": [{"bar": 1, "price": 2600, "kind": "high"},
                   {"bar": 1, "price": 2500, "kind": "low"},
                   {"bar": 2, "price": 2610, "kind": "high"}],
        "session_levels": [
            {"label": "london", "high": 2650, "low": 2550},
            {"label": "london", "high": 2700, "low": 2400},
            {"label": "asia", "high": 2620, "low": 2580}],
    }, ["swings", "session_levels"])
    assert [s["bar"] for s in out["swings"]] == [2.0]
    assert [s["label"] for s in out["session_levels"]] == ["asia"]


# --- instrument claim vocabulary ------------------------------------
@pytest.mark.parametrize("inst", [
    "EVIL", "LIVE-XAUUSD", "XAUUSD-LIVE", "TAKENOW", "TOKENS",
    "HOLDS", "live1", "SECRET-XAU", "dloh", "XAUUSD.",
])
def test_claim_instrument_never_prints(inst):
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_instrument
    page = build_terminal_page(instrument=inst)
    assert f">{inst}<" not in page
    assert _clean_instrument(inst) in ("", "XAUUSD")


def test_honest_instrument_still_prints():
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_instrument
    assert ">XAUUSD<" in build_terminal_page(instrument="XAUUSD")
    assert _clean_instrument("XAUUSD") == "XAUUSD"
    assert _clean_instrument("EURUSD") == "EURUSD"


# --- hook BaseException / forged provenance -------------------------
def _serve(hook):
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(hook), port=0)
    srv.start()
    return srv


def test_hook_baseexception_answers_500_not_thread_death():
    def boom(_h, _b):
        raise KeyboardInterrupt()
    srv = _serve(boom)
    try:
        assert _status(_post(_port(srv))) == 500
        # Server still answers afterwards.
        assert _status(_post(_port(srv))) == 500
    finally:
        srv.stop()


def test_invisible_error_reply_is_500():
    srv = _serve(lambda _h, _b: (400, {
        "status": "error", "error": "bad\u200brequest"}))
    try:
        assert _status(_post(_port(srv))) == 500
    finally:
        srv.stop()


def test_future_detected_at_never_rides_banner():
    from goldenswing.charts.terminal_server import _clean_divergences
    future = (datetime.now(timezone.utc)
              + timedelta(days=365)).isoformat()
    out = _clean_divergences([{
        "trade_id": "t1", "divergence_seq": 1,
        "detected_at": future, "event": "x", "note": "y"}])
    assert out["divergences"][0]["detected_at"] is None
    recent = (datetime.now(timezone.utc)
              - timedelta(hours=1)).isoformat()
    out = _clean_divergences([{
        "trade_id": "t1", "divergence_seq": 1,
        "detected_at": recent, "event": "x", "note": "y"}])
    assert out["divergences"][0]["detected_at"] == recent


def test_composed_hostile_then_honest(server):
    for extra in (b"Forwarded: host=evil.example\r\n",
                  b"Content_Length: 1\r\n"):
        assert _status(_post(_port(server), extra)) in (400, 403)
    assert _status(_post(_port(server))) == 200
