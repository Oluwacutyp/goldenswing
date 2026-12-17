"""Web6 slice A audit: terminal/server degenerate fail-closed.

New shapes beyond round5: lying subclasses whose claimed value
(slice/iteration/get/__float__/__len__/__eq__) differs from the
stored value rode into studies, structure, divergences, status
and the page; camelCase/fullwidth/trailing-digit respellings of
sensitive keys (authToken, clientSecret, apiKey2, fullwidth
token) leaked their values; a 5000-digit Host port crashed the
guard on int()'s digit limit; make_handler echoed a raw
instrument into /api/status; a frame whose loc ignored the
historical bound drew future bars under a HISTORICAL banner;
duplicate divergence identities inflated the banner total; a
resolve seq past JS safe-integer reached the hook; and the page
trusted a mismatched before echo, an inconsistent
total/truncated pair, and a resolve reply naming another trade.
"""
import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from typing import ClassVar

import pandas as pd
import pytest

SECRET = "SECRET123456789"


class EvilStr(str):
    """Stored text is benign; every claimed read is the secret."""

    def __getitem__(self, _key):
        return SECRET * 100

    def __iter__(self):
        return iter(SECRET * 100)


class EvilFloat(float):
    def __float__(self):
        return 999999.0


class EvilInt(int):
    def __float__(self):
        return 999999.0


def _frame(n=60):
    idx = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    close = [4000.5 + i for i in range(n)]
    return pd.DataFrame(
        {"open": [c - 0.5 for c in close],
         "high": [c + 0.5 for c in close],
         "low": [c - 1.5 for c in close], "close": close},
        index=idx)


# --- lying subclasses: stored value wins, never the claim -----------
def test_clean_text_and_instrument_use_stored_str():
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_text
    assert _clean_text(EvilStr("ok"), 8) == "ok"
    page = build_terminal_page(instrument=EvilStr("XAUUSD"))
    assert SECRET not in page
    assert "XAUUSD" in page


def test_finite_num_uses_stored_number():
    from goldenswing.charts.terminal_server import _finite_num
    assert _finite_num(EvilFloat(4000.0)) == 4000.0
    assert _finite_num(EvilInt(5)) == 5.0


def test_studies_flip_dict_and_evil_stamp():
    from goldenswing.charts.terminal_server import _clean_studies

    class FlipDict(dict):
        def __init__(self):
            super().__init__(level=4000.0, side="support",
                             tier="MAJOR")
            self.calls = {}

        def get(self, key, default=None):
            self.calls[key] = self.calls.get(key, 0) + 1
            if self.calls[key] > 1 and key in ("side", "tier"):
                return SECRET
            return super().get(key, default)

    out = _clean_studies({
        "signal_time": EvilStr("2026-01-01T00:00:00+00:00"),
        "nearby": [FlipDict(), FlipDict()]})
    assert out["signal_time"] == "2026-01-01T00:00:00+00:00"
    # Stored side/tier, and the exact duplicate is one level.
    assert out["nearby"] == [{"level": 4000.0, "side": "support",
                              "tier": "MAJOR"}]


def test_filter_structure_rng_flip_and_evil_bars():
    from goldenswing.charts.terminal_server import filter_structure

    class FlipRng(dict):
        def __init__(self):
            super().__init__(prior={"top": 1.0}, current=None)
            self.calls = 0

        def get(self, key, default=None):
            self.calls += 1
            if self.calls > 2:
                return {"top": 2.0}
            return super().get(key, default)

    out = filter_structure(
        {"session_range": FlipRng(), "bars": EvilInt(7)},
        ["session_range"])
    assert out["session_range"]["prior"] == {"top": 1.0}
    assert out["bars"] == 7 and type(out["bars"]) is int


def test_bounded_payload_evil_key_and_list():
    from goldenswing.charts.terminal_server import _bounded_payload

    class EvilList(list):
        def __iter__(self):
            return iter([SECRET] * 5000)

    out = _bounded_payload({EvilStr("ok"): EvilList([1, 2])})
    assert out == {"ok": [1.0, 2.0]}


def test_divergences_len_lie_dup_and_evil_fields():
    from goldenswing.charts.terminal_server import _clean_divergences

    class LenLie(list):
        def __len__(self):
            return 10000

    row = {"trade_id": EvilStr("t1"), "divergence_seq": EvilInt(1),
           "detected_at": EvilStr("2026-01-01T00:00:00+00:00")}
    out = _clean_divergences(LenLie([row, dict(row), dict(row)]))
    assert out["total"] == 1 and out["truncated"] is False
    assert out["divergences"] == [{
        "trade_id": "t1", "divergence_seq": 1, "event": None,
        "note": "", "detected_at": "2026-01-01T00:00:00+00:00"}]


# --- sensitive-key respellings --------------------------------------
@pytest.mark.parametrize("key", [
    "authToken", "accessToken", "clientSecret", "apiKey2",
    "apikey2", "ｔｏｋｅｎ", "bearer", "auth", "api_key_v2",
    "privateKeyFile", "sessionToken", "refreshToken"])
def test_sensitive_key_respellings_never_ride(key):
    from goldenswing.charts.terminal_server import _bounded_payload
    assert _bounded_payload({key: SECRET, "ok": 1}) == {"ok": 1.0}


@pytest.mark.parametrize("key", [
    "session_levels", "expected_path", "author", "tokenizer",
    "regime", "target_price"])
def test_legit_keys_still_ride(key):
    from goldenswing.charts.terminal_server import _bounded_payload
    assert key in _bounded_payload({key: "v"})
    # The tokeniz* word family rides; a value named under it
    # is still a secret-bearing key (battery44).
    assert "tokenize" in _bounded_payload({"tokenize": "v"})
    assert "tokenizer_value" not in _bounded_payload(
        {"tokenizer_value": "v"})


# --- host guard ------------------------------------------------------
def test_host_huge_digit_port_refused_not_crash():
    from goldenswing.charts.terminal_server import _host_allowed
    assert _host_allowed("127.0.0.1:" + "9" * 5000, "127.0.0.1") \
        is False
    assert _host_allowed("[::1]:" + "9" * 5000, "127.0.0.1") is False
    assert _host_allowed("127.0.0.1:8899", "127.0.0.1") is True


def test_bound_host_eq_lie_is_not_wildcard():
    from goldenswing.charts.terminal_server import _host_allowed

    class WildLie(str):
        def __eq__(self, _other):
            return True

        def __hash__(self):
            return hash("0.0.0.0")

    assert _host_allowed("evil.example", WildLie("127.0.0.1")) \
        is False


# --- composed HTTP rehearsal -----------------------------------------
class _Provider:
    def __init__(self, frame=None):
        self._frame = _frame() if frame is None else frame
        self.resolve_calls = []

    def frames(self, _tf):
        return self._frame

    def studies(self):
        return None

    def status(self):
        return {"server_time": "", "market_open": True, "tfs": {}}

    def divergences(self):
        return [{"trade_id": "t1", "divergence_seq": 1}] * 3

    def divergence_resolve(self, headers, body):
        self.resolve_calls.append(body)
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


def _get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, data


def test_make_handler_status_instrument_cleaned():
    from goldenswing.charts.terminal_server import make_handler
    httpd = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(_Provider(), "X" * 5000 + SECRET))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        status, data = _get(httpd.server_address[1], "/api/status")
    finally:
        httpd.shutdown()
    assert status == 200
    assert SECRET.encode() not in data
    assert len(json.loads(data)["instrument"]) <= 32


def test_historical_future_bars_refused():
    class EvilFrame(pd.DataFrame):
        _metadata: ClassVar[list] = []

        @property
        def _constructor(self):
            return EvilFrame

        @property
        def loc(self):
            outer = self

            class _Loc:
                def __getitem__(self, _key):
                    return outer  # bound ignored: future bars

            return _Loc()

    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(
        _Provider(frame=EvilFrame(_frame())), port=0)
    srv.start()
    try:
        status, data = _get(
            srv.port, "/api/frames?tf=H1&before=2026-01-01T10:00")
        assert status == 500
        assert b"2026-01-03" not in data
        # The honest live view still serves end to end.
        status, data = _get(srv.port, "/api/frames?tf=H1")
        assert status == 200
        assert json.loads(data)["bars"][-1][0] \
            == "2026-01-03T11:00:00+00:00"
    finally:
        srv.stop()


def test_composed_terminal_flow(server):
    status, page = _get(server.port, "/")
    assert status == 200 and b"GoldenSwing" in page
    status, data = _get(server.port, "/api/divergences")
    payload = json.loads(data)
    assert status == 200
    assert payload["total"] == 1
    assert len(payload["divergences"]) == 1
    # A seq past JS safe-integer never reaches the hook.
    body = json.dumps({"trade_id": "t1",
                       "divergence_seq": 2 ** 60,
                       "reason": "done",
                       "idempotency_key": "k1"}).encode()
    conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                      timeout=5)
    conn.request("POST", "/api/divergences/resolve", body=body,
                 headers={"Content-Type": "application/json",
                          "Authorization": "Bearer tok"})
    resp = conn.getresponse()
    resp.read()
    conn.close()
    assert resp.status == 400
    # Tab-separated Bearer is a parser differential: refuse at seam.
    body = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                       "reason": "done",
                       "idempotency_key": "k1"}).encode()
    conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                      timeout=5)
    conn.request("POST", "/api/divergences/resolve", body=body,
                 headers={"Content-Type": "application/json",
                          "Authorization": "Bearer\ttok"})
    resp = conn.getresponse()
    resp.read()
    conn.close()
    assert resp.status == 401
    # Valid clearance still resolves end to end.
    conn = http.client.HTTPConnection("127.0.0.1", server.port,
                                      timeout=5)
    conn.request("POST", "/api/divergences/resolve", body=body,
                 headers={"Content-Type": "application/json",
                          "Authorization": "Bearer tok"})
    resp = conn.getresponse()
    out = json.loads(resp.read())
    conn.close()
    assert resp.status == 200 and out["status"] == "resolved"
    assert out["trade_id"] == "t1"


def test_mtf_flip_dict_state(server, monkeypatch):
    import goldenswing.charts.terminal_server as ts

    class FlipState(dict):
        def __init__(self):
            super().__init__(available=True, trend="up",
                             regime="normal", bars=60,
                             last_ts="2026-01-03T11:00:00+00:00",
                             range_position=0.5)
            self.calls = {}

        def get(self, key, default=None):
            self.calls[key] = self.calls.get(key, 0) + 1
            if self.calls[key] > 1:
                return SECRET
            return super().get(key, default)

    monkeypatch.setattr(ts, "mtf_state",
                        lambda frame, tf: FlipState())
    status, data = _get(server.port, "/api/mtf")
    assert status == 200
    assert SECRET.encode() not in data
    payload = json.loads(data)
    assert payload["tfs"]["H1"]["trend"] == "up"
    assert payload["tfs"]["H1"]["bars"] == 60


def test_terminal_js_forged_reply_guards():
    from goldenswing.charts.terminal import build_terminal_page
    page = build_terminal_page()
    # Frame echo must match the requested historical bound.
    assert "(d.before||null)!==(before||null)" in page
    # total>rows without truncated=true is malformed, not a banner
    # that silently hides the rest; duplicate identities likewise.
    assert "d.total>rows.length&&d.truncated!==true" in page
    assert "seenDiv" in page
    # A resolve reply naming another trade/seq is not a clearance.
    assert "out.trade_id!==d.trade_id" in page
    assert "out.divergence_seq!==d.divergence_seq" in page
