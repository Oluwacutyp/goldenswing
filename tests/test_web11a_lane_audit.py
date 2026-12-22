"""Web11 slice A audit: terminal HTTP/divergence, round 11.

New shapes rounds 2-10 missed (probed RED on base 3e717e4):
proxy/credential header synonyms (X-Forwarded-Scheme, Via,
CF-Connecting-IP, Proxy-Authorization, X-Authorization,
Authorization2, Referrer, compound ContentLength/SecFetchSite,
Upgrade/WebSocket framing, Connection plural/TE/proxy tokens)
reached the mutation; plain-English secret synonyms/plurals/
compounds/encoded/reversed dress (otp/totp/auth-code/recovery
code was, passwords were, secrets are, password is:/->,
dashboardpassword, pass/word, drowssap, password%20was%20)
rode _clean_text, the clearance reason and the core journal;
sensitive keys pin/authcode/recovery_code/wallet/entropy/
signing rode bounded payloads; verdict/authority instruments
(BUY/SELL/LONG/SHORT/APPROVED/GUARANTEE/ADMIN/BUYNOW/YUB)
printed as the symbol; conflicting breaks/liquidity/fvgs,
case-twin session labels, string-bar swings, expected-path
point conflicts and a swing conflict past the 1000 render cap
all rendered, missing-list truncation hid unmeasured groups,
and generator/set groups read as empty; in divergence_api a
needs_review synonym (1/"true") or digit-string seq hid an
active divergence the startup gate still blocks on, a secret/
invisible reason or actor journaled through the core seam,
broker-state secret text/keys journaled, a future detected_at
and future cleared_at rode as provenance, while honest
Decimal/Fraction/numpy broker numbers were refused.
"""
import json
import os
import pathlib
import socket
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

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


# --- header proxy/credential synonyms -------------------------------
@pytest.mark.parametrize("extra", [
    b"X-Forwarded: host=evil.example\r\n",
    b"X-Forwarded-Scheme: https\r\n",
    b"X-Forwarded-Server: evil.example\r\n",
    b"X-Forwarded-Path: /api/divergences/resolve\r\n",
    b"Forwarded-For: 203.0.113.9\r\n",
    b"X-Host: evil.example\r\n",
    b"X-HTTP-Host-Override: evil.example\r\n",
    b"Host-Override: evil.example\r\n",
    b"X-Original-Host: evil.example\r\n",
    b"X-Real-Host: evil.example\r\n",
    b"X-Proxy-Host: evil.example\r\n",
    b"Via: 1.1 evil.example\r\n",
    b"CF-Connecting-IP: 203.0.113.9\r\n",
    b"True-Client-IP: 203.0.113.9\r\n",
    b"X-Client-IP: 203.0.113.9\r\n",
    b"Proxy-Authorization: Basic " + SECRET.encode() + b"\r\n",
    b"Proxy-Connection: keep-alive\r\n",
    b"X-Authorization: Bearer evil\r\n",
    b"Authorization2: Bearer evil\r\n",
    b"Auth: Bearer evil\r\n",
    b"Referrer: https://evil.example/\r\n",
    b"ContentLength: 999\r\n",
    b"ContentLengths: 999\r\n",
    b"SecFetchSite: cross-site\r\n",
    b"Upgrade: websocket\r\n",
    b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n",
    b"Connection: content-lengths\r\n",
    b"Connection: hosts\r\n",
    b"Connection: TE\r\n",
    b"Connection: x-forwarded-host\r\n",
    b"Connection: proxy-authorization\r\n",
    b"Connection: upgrade\r\n",
])
def test_proxy_or_credential_twin_never_mutates(server, extra):
    assert _status(_post(_port(server), extra)) in (400, 403)
    assert server._provider.resolve_calls == []


def test_honest_get_and_resolve_still_work(server):
    raw = _raw(_port(server),
               b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    assert _status(raw) == 200 and b'"market_open"' in raw
    raw = _raw(_port(server),
               b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    assert _status(raw) == 200 and b"GoldenSwing" in raw
    assert _status(_post(_port(server))) == 200


# --- secret vocabulary ----------------------------------------------
@pytest.mark.parametrize("text", [
    f"otp was {SECRET}",
    f"totp is {SECRET}",
    f"auth code is {SECRET}",
    f"recovery code is {SECRET}",
    f"verification code is {SECRET}",
    f"access key was {SECRET}",
    f"secret key was {SECRET}",
    f"signing key was {SECRET}",
    f"passwords were {SECRET}",
    f"tokens were {SECRET}",
    f"secrets are {SECRET}",
    f"password is: {SECRET}",
    f"password: is {SECRET}",
    f"password -> {SECRET}",
    f"password - {SECRET}",
    f"session was {SECRET}",
    f"bearer was {SECRET}",
    f"dashboardpassword was {SECRET}",
    f"pass/word was {SECRET}",
    f"pass|word was {SECRET}",
    f"drowssap was {SECRET}",
    f"password%20was%20{SECRET}",
])
def test_secret_synonym_never_rides_clean_text(text):
    from goldenswing.charts.terminal_server import _clean_text
    assert SECRET not in (_clean_text(text, 512) or "")


@pytest.mark.parametrize("key", ["pin", "authcode", "recovery_code",
                                 "wallet", "entropy", "signing"])
def test_sensitive_key_synonym_never_rides(key):
    from goldenswing.charts.terminal_server import _bounded_payload
    assert SECRET not in json.dumps(
        _bounded_payload({key: SECRET, "ok": 1}))


@pytest.mark.parametrize("reason", [
    f"otp was {SECRET}",
    f"passwords were {SECRET}",
    f"checked, recovery code is {SECRET}",
])
def test_secret_synonym_reason_never_reaches_hook(server, reason):
    body = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                       "reason": reason,
                       "idempotency_key": "k1"}).encode()
    assert _status(_post(_port(server), body=body)) == 400
    assert server._provider.resolve_calls == []


# --- verdict/authority instruments -----------------------------------
@pytest.mark.parametrize("inst", [
    "BUY", "SELL", "LONG", "SHORT", "ENTER", "APPROVED",
    "VERIFIED", "CONFIRMED", "GUARANTEE", "GUARANTEES",
    "EXECUTE", "CLEARED", "RESOLVED", "AUTHORIZED", "ADMIN",
    "SIGNAL", "ALERT", "PROFIT", "BUYNOW", "SELLNOW", "BUYS",
    "YUB", "LLES", "OWNER-XAU", "EXITNOW",
])
def test_verdict_instrument_never_prints(inst):
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_instrument
    assert f">{inst}<" not in build_terminal_page(instrument=inst)
    assert _clean_instrument(inst) in ("", "XAUUSD")


@pytest.mark.parametrize("inst", ["XAUUSD", "EURUSD", "GOLD",
                                  "RUSSELL", "NAS100", "US30"])
def test_honest_instrument_still_prints(inst):
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_instrument
    assert f">{inst}<" in build_terminal_page(instrument=inst)
    assert _clean_instrument(inst) == inst


# --- structure conflicts / truncation / generator dissent -------------
def test_conflicting_structure_groups_drop_claim():
    from goldenswing.charts.terminal_server import filter_structure
    out = filter_structure({
        "breaks": [{"bar": 1, "level": 2600, "direction": 1},
                   {"bar": 1, "level": 2500, "direction": -1},
                   {"bar": 2, "level": 2610, "direction": 1}],
        "liquidity": [{"bar": 1, "level": 2600},
                      {"bar": 1, "level": 2500},
                      {"bar": 3, "level": 2620}],
        "fvgs": [{"created_bar": 1, "top": 2610, "bottom": 2600,
                  "direction": 1},
                 {"created_bar": 1, "top": 2510, "bottom": 2500,
                  "direction": -1},
                 {"created_bar": 4, "top": 2630, "bottom": 2620,
                  "direction": 1}],
        "session_levels": [
            {"label": "London", "high": 2650, "low": 2550},
            {"label": "london", "high": 2700, "low": 2400},
            {"label": "asia", "high": 2620, "low": 2580}],
        "swings": [{"bar": "1", "price": 2600, "kind": "high"},
                   {"bar": 1, "price": 2500, "kind": "low"},
                   {"bar": 2, "price": 2610, "kind": "high"}],
        "expected_path": {"points": [
            {"bar": 1, "price": 2600}, {"bar": 1, "price": 2400},
            {"bar": 5, "price": 2450}], "target_price": 2450},
    }, ["breaks", "liquidity", "fvgs", "session_levels",
        "swings", "expected_path"])
    assert [r["bar"] for r in out["breaks"]] == [2.0]
    assert [r["bar"] for r in out["liquidity"]] == [3.0]
    assert [r["created_bar"] for r in out["fvgs"]] == [4.0]
    assert [r["label"] for r in out["session_levels"]] == ["asia"]
    assert [r["bar"] for r in out["swings"]] == [2.0]
    assert [p["bar"] for p in
            out["expected_path"]["points"]] == [5.0]


def test_swing_conflict_past_render_cap_drops_claim():
    from goldenswing.charts.terminal_server import filter_structure
    rows = [{"bar": i, "price": 2600, "kind": "high"}
            for i in range(1000)]
    rows.append({"bar": 0, "price": 2400, "kind": "low"})
    out = filter_structure({"swings": rows}, ["swings"])
    assert all(r["bar"] != 0.0 for r in out["swings"])


def test_missing_truncation_is_named():
    from goldenswing.charts.terminal_server import filter_structure
    out = filter_structure(
        {"missing": [{"what": f"g{i}", "reason": "x"}
                     for i in range(60)]}, [])
    assert len(out["missing"]) > 50 or any(
        "truncat" in json.dumps(m) or "more" in json.dumps(m)
        for m in out["missing"])


def test_generator_and_set_groups_are_read_not_empty():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_studies,
        filter_structure,
    )
    out = filter_structure(
        {"swings": ({"bar": i, "price": 2600 + i, "kind": "high"}
                    for i in range(3))},
        (name for name in ["swings"]))
    assert len(out["swings"]) == 3
    studies = _clean_studies({"nearby": (
        {"level": 2600, "side": "Support", "tier": "major"}
        for _ in range(1))})
    assert studies["nearby"] == [
        {"level": 2600.0, "side": "support", "tier": "MAJOR"}]
    bounded = _bounded_payload(
        {"a": (i for i in [1, 2]), "b": {3, 4}})
    assert bounded["a"] == [1.0, 2.0]
    assert sorted(bounded["b"]) == [3.0, 4.0]


# --- divergence_api ---------------------------------------------------
def _seed(tmp_path, rec):
    journal = tmp_path / "journal.jsonl"
    journal.write_text(json.dumps(rec) + "\n")
    return str(journal), str(tmp_path / "claims")


@pytest.mark.parametrize("needs_review", [1, 1.0, "true", "Yes"])
def test_needs_review_synonym_opens_and_resolves(tmp_path,
                                                 needs_review):
    from goldenswing.live.divergence_api import (
        handle_resolve_request,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, {
        "type": "reconciliation", "needs_review": needs_review,
        "trade_id": "t1", "seq": 1})
    assert [r["trade_id"]
            for r in list_active_divergences(journal)] == ["t1"]
    code, out = handle_resolve_request(
        {"Authorization": f"Bearer {TOKEN}"},
        {"trade_id": "t1", "divergence_seq": 1,
         "reason": "checked", "idempotency_key": "k1"},
        journal_path=journal,
        fetch_broker_state=lambda: {"positions": []},
        actor_from_token=TOKEN, claims_dir=claims)
    assert code == 200 and out["status"] == "resolved"
    assert list_active_divergences(journal) == []


def test_digit_string_seq_is_visible_not_all_clear(tmp_path):
    from goldenswing.live.divergence_api import (
        handle_resolve_request,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, {
        "type": "reconciliation", "needs_review": True,
        "trade_id": "t1", "seq": "1"})
    rows = list_active_divergences(journal)
    assert rows and rows[0]["divergence_seq"] == 1
    # The journal seq counter itself is forged in this
    # spelling, so append refuses: visible and still active
    # (500), never silently all-clear or falsely resolved.
    code, _out = handle_resolve_request(
        {"Authorization": f"Bearer {TOKEN}"},
        {"trade_id": "t1", "divergence_seq": 1,
         "reason": "checked", "idempotency_key": "k1"},
        journal_path=journal,
        fetch_broker_state=lambda: {"positions": []},
        actor_from_token=TOKEN, claims_dir=claims)
    assert code == 500
    assert len(list_active_divergences(journal)) == 1


@pytest.mark.parametrize("field,value", [
    ("reason", f"password was {SECRET}"),
    ("reason", f"otp was {SECRET}"),
    ("reason", "checked\u200bok"),
    ("reason", "checked\U000e0001ok"),
    ("actor", "dash\u200bboard"),
    ("actor", f"token={SECRET}"),
])
def test_secret_or_invisible_provenance_never_journals(
        tmp_path, field, value):
    from goldenswing.live.divergence_api import (
        ValidationError,
        list_active_divergences,
        resolve_divergence_provenance,
    )
    journal, claims = _seed(tmp_path, {
        "type": "reconciliation", "needs_review": True,
        "trade_id": "t1", "seq": 1})
    kwargs = {"trade_id": "t1", "divergence_seq": 1,
              "reason": "checked", "idempotency_key": "k1",
              "actor": "dashboard",
              "broker_state": {"positions": []},
              "claims_dir": claims}
    kwargs[field] = value
    with pytest.raises(ValidationError):
        resolve_divergence_provenance(journal, **kwargs)
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


@pytest.mark.parametrize("broker", [
    {"note": f"password was {SECRET}"},
    {"pin": SECRET, "positions": []},
    {"positions": [{"authcode": SECRET}]},
])
def test_broker_secret_never_journals(tmp_path, broker):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
        resolve_divergence_provenance,
    )
    journal, claims = _seed(tmp_path, {
        "type": "reconciliation", "needs_review": True,
        "trade_id": "t1", "seq": 1})
    with pytest.raises(BrokerUnavailable):
        resolve_divergence_provenance(
            journal, trade_id="t1", divergence_seq=1,
            reason="checked", idempotency_key="k1",
            actor="dashboard", broker_state=broker,
            claims_dir=claims)
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


def test_honest_numeric_broker_state_resolves(tmp_path):
    from goldenswing.live.divergence_api import resolve_divergence_provenance
    journal, claims = _seed(tmp_path, {
        "type": "reconciliation", "needs_review": True,
        "trade_id": "t1", "seq": 1})
    broker = {"positions": [{"ticket": 7,
                             "price": Decimal("2600.5"),
                             "volume": Fraction(1, 100)}]}
    try:
        import numpy as np
        broker["positions"][0]["ticket"] = np.int64(7)
        broker["equity"] = np.float64(1000.0)
    except ImportError:
        pass
    out = resolve_divergence_provenance(
        journal, trade_id="t1", divergence_seq=1,
        reason="checked", idempotency_key="k1",
        actor="dashboard", broker_state=broker,
        claims_dir=claims)
    assert out["status"] == "resolved"
    record = json.loads(pathlib.Path(journal).read_text().splitlines()[-1])
    assert record["broker_state"]["positions"][0]["price"] == 2600.5


def test_core_list_redacts_secret_and_future_stamp(tmp_path):
    from goldenswing.live.divergence_api import list_active_divergences
    journal, _claims = _seed(tmp_path, {
        "type": "reconciliation", "needs_review": True,
        "trade_id": "t1", "seq": 1,
        "detected_at": "2099-01-01T00:00:00+00:00",
        "event": f"passcode was {SECRET}",
        "note": f"password was {SECRET}"})
    row = list_active_divergences(journal)[0]
    assert SECRET not in json.dumps(row)
    assert row["detected_at"] is None


def test_future_cleared_at_never_journals(tmp_path):
    from goldenswing.live.divergence_api import (
        ValidationError,
        list_active_divergences,
        resolve_divergence_provenance,
    )
    journal, claims = _seed(tmp_path, {
        "type": "reconciliation", "needs_review": True,
        "trade_id": "t1", "seq": 1})
    future = datetime.now(timezone.utc) + timedelta(days=365)
    with pytest.raises(ValidationError):
        resolve_divergence_provenance(
            journal, trade_id="t1", divergence_seq=1,
            reason="checked", idempotency_key="k1",
            actor="dashboard", broker_state={"positions": []},
            now=future, claims_dir=claims)
    assert len(list_active_divergences(journal)) == 1
    assert os.path.exists(journal)


def test_composed_hostile_then_honest(server):
    for extra in (b"Via: 1.1 evil.example\r\n",
                  b"Proxy-Authorization: Basic "
                  + SECRET.encode() + b"\r\n"):
        assert _status(_post(_port(server), extra)) in (400, 403)
    assert server._provider.resolve_calls == []
    assert _status(_post(_port(server))) == 200
