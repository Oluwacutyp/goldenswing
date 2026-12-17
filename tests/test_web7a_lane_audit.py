"""Web7 slice A audit: terminal HTTP degenerate fail-closed.

New shapes rounds 2-6 missed (probed RED on base c48fc16):
request-line respellings (tab/multi-space separators, HTTP/1.9,
HTTP/0.9 with no Host guard, bare-LF line) were served; a
space-before-colon ``Host : evil`` read as missing Host and
bypassed the rebinding guard; duplicate Transfer-Encoding /
Authorization / Origin and TE+CL framing were served on GET;
junk Content-Length on GET was served; semicolon path params,
fragments and unknown query params rode every route including
the resolve mutation; ``Expect: 100-continue`` was granted
before Host/auth/length checks; a foreign Origin and junk
Content-Type parameters reached the resolve hook with every
client header (cookies included); a hook reply naming another
trade/seq or an invented status was relayed as success; a
slow-drip client reset the per-recv timeout forever; and
handler errors printed tracebacks to the engine log.
"""
import http.client
import json
import socket
import time

import pytest

BODY = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                   "reason": "checked",
                   "idempotency_key": "k1"}).encode()
AUTH = {"Content-Type": "application/json",
        "Authorization": "Bearer <redacted>"}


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
        self.resolve_calls.append((headers, body))
        # Model the real hook's token authority (GS_DASHBOARD_TOKEN
        # compare lives there); shape alone never authorizes.
        auth = next((v for k, v in headers.items()
                     if k.lower() == "authorization"), None)
        if auth != "Bearer <redacted>":
            return 401, {"status": "error", "error": "unauthorized"}
        if self.hook is not None:
            return self.hook
        return 200, {"status": "resolved",
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"]}


@pytest.fixture()
def server():
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(), port=0)
    srv.start()
    yield srv
    srv.stop()


def _status_of(raw: bytes) -> int:
    first = raw.split(b"\r\n", 1)[0].split(b" ")
    return int(first[1]) if len(first) > 1 and first[1].isdigit() \
        else 0


def _raw_close(port, payload: bytes) -> bytes:
    """Send, half-close, read to EOF (server must close)."""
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


def _raw_peek(port, payload: bytes, wait=1.0) -> bytes:
    """Send without half-close; collect whatever answers."""
    with socket.create_connection(("127.0.0.1", port),
                                  timeout=5) as sock:
        sock.sendall(payload)
        sock.settimeout(wait)
        chunks = []
        try:
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
        except TimeoutError:
            pass
    return b"".join(chunks)


def _post_raw(port, target=b"/api/divergences/resolve",
              extra=b"", body=BODY, auth=b"Bearer <redacted>",
              ctype=b"application/json"):
    return _raw_close(port, (
        b"POST " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Content-Type: " + ctype + b"\r\n"
        b"Authorization: " + auth + b"\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        + extra + b"\r\n" + body))


# --- request-line respellings --------------------------------------
@pytest.mark.parametrize("line", [
    b"GET\t/api/status\tHTTP/1.1",
    b"GET  /api/status  HTTP/1.1",
    b"GET /api/status HTTP/1.9",
    b"GET /api/status HTTP/1.2",
    b"GET /api/status",                    # HTTP/0.9: no Host guard
    b"get /api/status HTTP/1.1",
])
def test_request_line_respellings_refused(server, line):
    resp = _raw_close(server.port, line
                      + b"\r\nHost: 127.0.0.1\r\n"
                        b"Connection: close\r\n\r\n")
    assert _status_of(resp) in (400, 501)
    assert b"market_open" not in resp


def test_bare_lf_request_line_refused(server):
    resp = _raw_close(server.port, (
        b"GET /api/status HTTP/1.1\nHost: 127.0.0.1\n"
        b"Connection: close\n\n"))
    assert _status_of(resp) == 400
    assert b"market_open" not in resp


# --- header framing -------------------------------------------------
@pytest.mark.parametrize("headers", [
    b"Host : evil.example",                 # space before colon
    b"Host: 127.0.0.1\r\nX-Fold: a\r\n b",  # obs-fold
    b"Host: 127.0.0.1\r\nX-Nul: a\x00b",    # control in value
    (b"Host: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n"
     b"Transfer-Encoding: identity"),
    (b"Host: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n"
     b"Content-Length: 4"),
    (b"Host: 127.0.0.1\r\nAuthorization: Bearer <redacted>\r\n"
     b"authorization: Bearer <redacted>"),
    (b"Host: 127.0.0.1\r\nOrigin: http://127.0.0.1\r\n"
     b"Origin: https://evil.example"),
    b"Host: 127.0.0.1\r\nContent-Length: -5",
    b"Host: 127.0.0.1\r\nContent-Length: 0005",
    b"Host: 127.0.0.1\r\nContent-Length: +5",
    b"Host: 127.0.0.1\r\nConnection: keep-alive, Content-Length",
    b"Host: 127.0.0.1\r\nConnection: Transfer-Encoding",
])
def test_header_framing_tricks_refused(server, headers):
    resp = _raw_close(server.port, (
        b"GET /api/status HTTP/1.1\r\n" + headers
        + b"\r\nConnection: close\r\n\r\n"))
    assert _status_of(resp) == 400, headers
    assert b"market_open" not in resp


def test_chunked_get_refused_not_served(server):
    resp = _raw_close(server.port, (
        b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n"))
    assert _status_of(resp) == 400
    assert b"market_open" not in resp


# --- path / query smuggling -----------------------------------------
@pytest.mark.parametrize("target", [
    b"/api/status;admin=1",
    b"/api/status#fragment",
    b"/api/status?admin=1",
    b"/api/status?",
    b"/api/divergences?x=1&x=2",
    b"/api/mtf?tf=H1",
    b"/?x=1",
    b"/evidence?x=1",
    b"/api/frames?tf=H1&admin=1",
    b"/api/frames?tf=H1&tf%5B%5D=M5",
    b"/api/frames?tf=H1;",
    b"/api/frames?tf=H1&overlays=all;swings",
])
def test_path_query_smuggles_refused(server, target):
    resp = _raw_close(server.port, (
        b"GET " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Connection: close\r\n\r\n"))
    assert _status_of(resp) == 400, target


@pytest.mark.parametrize("target", [
    b"/api/divergences/resolve?admin=1",
    b"/api/divergences/resolve#fragment",
    b"/api/divergences/resolve;admin=1",
    b"/api/divergences/resolve?",
])
def test_resolve_target_smuggles_never_mutate(server, target):
    resp = _post_raw(server.port, target=target)
    assert _status_of(resp) in (400, 405)
    assert server._provider.resolve_calls == []


# --- Expect: 100-continue is gated ----------------------------------
def _expect_headers(host=b"127.0.0.1", auth=None, length=None,
                    target=b"/api/divergences/resolve",
                    extra=b""):
    lines = [b"POST " + target + b" HTTP/1.1",
             b"Host: " + host,
             b"Content-Type: application/json",
             b"Expect: 100-continue",
             b"Content-Length: "
             + str(len(BODY) if length is None else length).encode()]
    if auth is not None:
        lines.append(b"Authorization: " + auth)
    if extra:
        lines.append(extra)
    return b"\r\n".join(lines) + b"\r\n\r\n"


@pytest.mark.parametrize("payload,code", [
    (_expect_headers(host=b"evil.example",
                     auth=b"Bearer <redacted>"), 403),
    (_expect_headers(), 401),                       # no credential
    (_expect_headers(auth=b"Bearer"), 401),         # malformed
    (_expect_headers(auth=b"Bearer <redacted>", length=999999), 400),
    (_expect_headers(auth=b"Bearer <redacted>",
                     target=b"/api/status"), 405),
    (_expect_headers(auth=b"Bearer <redacted>",
                     extra=b"Origin: https://evil.example"), 403),
])
def test_expect_continue_gated(server, payload, code):
    resp = _raw_peek(server.port, payload)
    assert b"100 Continue" not in resp
    assert _status_of(resp) == code
    assert server._provider.resolve_calls == []


def test_expect_continue_honest_still_resolves(server):
    with socket.create_connection(("127.0.0.1", server.port),
                                  timeout=5) as sock:
        sock.sendall(_expect_headers(auth=b"Bearer <redacted>"))
        first = sock.recv(4096)
        assert b"100 Continue" in first
        sock.sendall(BODY)
        chunks = [first]
        while True:
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
    resp = b"".join(chunks)
    assert b"200" in resp and b"resolved" in resp
    assert len(server._provider.resolve_calls) == 1


# --- Origin / Content-Type on the mutation --------------------------
@pytest.mark.parametrize("extra", [
    b"Origin: https://evil.example\r\n",
    b"Origin: null\r\n",
    b"Origin: http://127.0.0.1@evil.example\r\n",
    b"Origin: http://evil.example:8899\r\n",
    b"Origin: ftp://127.0.0.1\r\n",
])
def test_foreign_origin_never_mutates(server, extra):
    resp = _post_raw(server.port, extra=extra)
    assert _status_of(resp) == 403
    assert server._provider.resolve_calls == []


@pytest.mark.parametrize("ctype", [
    b"application/json; charset=utf-7",
    b"application/json; charset=utf-8; charset=iso-8859-1",
    b"application/json; boundary=x",
    b"application/json;",
    b"application/json; charset",
])
def test_ctype_parameter_junk_refused(server, ctype):
    resp = _post_raw(server.port, ctype=ctype)
    assert _status_of(resp) == 415
    assert server._provider.resolve_calls == []


def test_same_origin_and_charset_still_resolve(server):
    resp = _post_raw(
        server.port,
        extra=b"Origin: http://127.0.0.1:8899\r\n",
        ctype=b'application/json; charset="utf-8"')
    assert _status_of(resp) == 200
    assert len(server._provider.resolve_calls) == 1


def test_hook_receives_only_the_credential(server):
    resp = _post_raw(server.port, extra=(
        b"Cookie: session=SECRETCOOKIE\r\n"
        b"X-Api-Key: SECRETKEY\r\n"
        b"User-Agent: probe\r\n"))
    assert _status_of(resp) == 200
    headers, _body = server._provider.resolve_calls[0]
    assert headers == {"Authorization": "Bearer <redacted>"}
    assert b"SECRET" not in resp


def test_unauthorized_names_bearer_challenge(server):
    resp = _post_raw(server.port, auth=b"Basic abc")
    assert _status_of(resp) == 401
    assert b"WWW-Authenticate: Bearer" in resp
    assert server._provider.resolve_calls == []


# --- hook reply identity / vocabulary --------------------------------
@pytest.mark.parametrize("hook", [
    (200, {"status": "resolved", "trade_id": "OTHER",
           "divergence_seq": 1}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 99}),
    (200, {"status": "pwned", "trade_id": "t1",
           "divergence_seq": 1}),
    (200, {"status": "error", "error": "nope"}),
    (403, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1}),
    (503, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1}),
])
def test_hook_reply_contradictions_are_500(hook):
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(hook=hook), port=0)
    srv.start()
    try:
        resp = _post_raw(srv.port)
    finally:
        srv.stop()
    assert _status_of(resp) == 500
    assert b"pwned" not in resp and b"OTHER" not in resp


def test_hook_pending_and_duplicate_still_relay():
    from goldenswing.charts.terminal_server import TerminalServer
    for hook in ((503, {"status": "pending", "error": "busy"}),
                 (200, {"status": "duplicate", "trade_id": "t1",
                        "divergence_seq": 1}),
                 (401, {"status": "error", "error": "unauthorized"})):
        srv = TerminalServer(_Provider(hook=hook), port=0)
        srv.start()
        try:
            resp = _post_raw(srv.port)
        finally:
            srv.stop()
        assert _status_of(resp) == hook[0]


# --- slow drip / error paths -----------------------------------------
def test_slow_drip_headers_hit_absolute_deadline(server,
                                                 monkeypatch):
    import goldenswing.charts.terminal_server as ts
    monkeypatch.setattr(ts, "_REQUEST_DEADLINE_S", 0.6,
                        raising=False)
    with socket.create_connection(("127.0.0.1", server.port),
                                  timeout=5) as sock:
        sock.sendall(b"GET /api/status HTTP/1.1\r\n"
                     b"Host: 127.0.0.1\r\n")
        # Each drip resets a per-recv timeout; the absolute
        # request deadline must still cut the connection.
        for i in range(8):
            time.sleep(0.25)
            try:
                sock.sendall(b"X-Drip-%d: v\r\n" % i)
            except OSError:
                break
        try:
            sock.sendall(b"Connection: close\r\n\r\n")
        except OSError:
            pass
        sock.settimeout(3)
        chunks = []
        try:
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
        except (TimeoutError, ConnectionResetError):
            pass
    resp = b"".join(chunks)
    assert b"200" not in resp.split(b"\r\n", 1)[0]
    assert b"market_open" not in resp
    # The honest fast request still serves afterwards.
    conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                      timeout=5)
    conn.request("GET", "/api/status")
    resp2 = conn.getresponse()
    assert resp2.status == 200
    resp2.read()
    conn.close()


def test_server_handle_error_never_prints_traceback(capsys):
    from goldenswing.charts.terminal_server import _BoundedHTTPServer
    srv = object.__new__(_BoundedHTTPServer)
    try:
        raise RuntimeError("SECRET-PATH /home/owner/journal")
    except RuntimeError:
        srv.handle_error(None, ("127.0.0.1", 1234))
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "SECRET-PATH" not in captured.err


def test_method_not_allowed_swallows_send_failure():
    from goldenswing.charts.terminal_server import make_handler
    cls = make_handler(_Provider(), "XAUUSD")
    handler = object.__new__(cls)
    handler.close_connection = False
    handler.command = "PUT"

    def boom(*_args, **_kwargs):
        raise RuntimeError("socket exploded SECRET")

    handler._send_json = boom
    handler.do_PUT()  # must not propagate into handle_error
    assert handler.close_connection is True


# --- composed rehearsal ----------------------------------------------
def test_composed_degenerate_sequence_then_honest(server):
    port = server.port
    # Unauthenticated / degenerate mutations first.
    for resp in (
            _post_raw(port, auth=b"Bearer wrong"),
            _post_raw(port, target=b"/api/divergences/resolve?x=1"),
            _post_raw(port, extra=b"Origin: https://evil.example\r\n"),
            _raw_close(port, b"DELETE /api/divergences/resolve "
                             b"HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                             b"Connection: close\r\n\r\n"),
            _raw_close(port, b"GET /api/divergences/resolve "
                             b"HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                             b"Connection: close\r\n\r\n")):
        assert _status_of(resp) != 200 or b"resolved" not in resp
    # The hook saw only the well-shaped wrong-token attempt
    # (validity is the hook's call); nothing else reached it.
    assert len(server._provider.resolve_calls) == 1
    # Honest read + honest authed mutation still work, no CORS.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/api/divergences",
                 headers={"Origin": "https://evil.example"})
    resp = conn.getresponse()
    payload = json.loads(resp.read())
    assert resp.status == 200 and payload["total"] == 1
    assert resp.getheader("Access-Control-Allow-Origin") is None
    assert resp.getheader("Cache-Control") == "no-store"
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", "/api/divergences/resolve", body=BODY,
                 headers=AUTH)
    resp = conn.getresponse()
    assert resp.status == 200
    assert json.loads(resp.read())["status"] == "resolved"
    conn.close()
    assert len(server._provider.resolve_calls) == 2
