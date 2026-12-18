"""Web9 slice A audit: terminal HTTP + divergence_api fail-closed.

New shapes rounds 2-8 missed (probed RED on base dfeb5a6):
a navigation-shaped Sec-Fetch-Mode/Dest/User drive and a
double-quoted charset respelling reached the mutation; a bidi
override in the clearance reason/actor/key journaled verbatim
(provenance spoofing); the hook could mutate the body dict it
was judged against and relay a clearance for another trade; a
journal_seq past JS safe-integer relayed as null beside
"resolved". In divergence_api: a duplicate Authorization whose
first copy was non-string slipped the duplicate check; the
token verifier callback could mutate the body before it was
snapshotted; duplicate JSON keys / NaN constants in a journal
line were last-wins (a clearance for seq 99 closed seq 1); the
broker-fetch callback could append its own clearance during
the recheck and the resolve appended a second one (TOCTOU);
an evil datetime year claim journaled 1999 provenance; two
token-map entries for one credential picked the last actor;
list_active echoed credential-shaped note/event/detected_at
text the terminal seam had to clean; a junk append return
forged journal_seq. In terminal helpers: a secret straddling
the _clean_text cap leaked its first characters, a sensitive
key longer than the truncation cap rode under its truncated
spelling, conflicting duplicate fib/nearby/divergence rows
kept the first claim, divergence totals past the render cap
counted duplicates, and an evil now.__sub__ read a stale feed
as live.
"""
import json
import os
import socket
import threading
from datetime import datetime, timedelta, timezone

import pytest

BODY = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                   "reason": "checked",
                   "idempotency_key": "k1"}).encode()
TOKEN = "web9a-token"
SECRET = "abcdefghijklmnop"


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
        self.resolve_calls.append((headers, dict(body)))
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


def _status_of(raw: bytes) -> int:
    first = raw.split(b"\r\n", 1)[0].split(b" ")
    return int(first[1]) if len(first) > 1 and first[1].isdigit() \
        else 0


def _raw_close(port, payload: bytes) -> bytes:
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


def _post_raw(port, target=b"/api/divergences/resolve",
              extra=b"", body=BODY, method=b"POST",
              ctype=b"application/json"):
    return _raw_close(port, (
        method + b" " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Content-Type: " + ctype + b"\r\n"
        b"Authorization: Bearer " + TOKEN.encode() + b"\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        + extra + b"\r\n" + body))


# --- encoded / leet route + method respellings ----------------------
@pytest.mark.parametrize("target,method", [
    (b"/%61pi/divergences/resolve", b"POST"),
    (b"/api%2fdivergences%2fresolve", b"POST"),
    (b"/api/divergences/resolve/", b"POST"),
    (b"/API/DIVERGENCES/RESOLVE", b"POST"),
    (b"/api/./divergences/resolve", b"POST"),
    (b"/api/divergences/resolve", b"P0ST"),
    (b"/api/divergences/resolve", b"post"),
])
def test_respelled_route_and_method_never_mutate(server, target,
                                                 method):
    resp = _post_raw(server.port, target=target, method=method)
    assert _status_of(resp) in (400, 405, 501)
    assert server._provider.resolve_calls == []


# --- Sec-Fetch navigation dress -------------------------------------
@pytest.mark.parametrize("extra", [
    (b"Sec-Fetch-Mode: navigate\r\nSec-Fetch-Dest: document\r\n"
     b"Sec-Fetch-Site: same-origin\r\n"),
    b"Sec-Fetch-Mode: navigate\r\n",
    b"Sec-Fetch-Dest: iframe\r\n",
    b"Sec-Fetch-User: ?1\r\n",
    b"Sec-Fetch-Mode: cors\r\nSec-Fetch-Mode: navigate\r\n",
    b"Sec-Fetch-Mode: websocket\r\n",
])
def test_navigation_shaped_fetch_never_mutates(server, extra):
    resp = _post_raw(server.port, extra=extra)
    assert _status_of(resp) in (400, 403)
    assert server._provider.resolve_calls == []


def test_honest_fetch_metadata_still_resolves(server):
    resp = _post_raw(server.port, extra=(
        b"Sec-Fetch-Mode: cors\r\nSec-Fetch-Dest: empty\r\n"
        b"Sec-Fetch-Site: same-origin\r\n"))
    assert _status_of(resp) == 200
    assert len(server._provider.resolve_calls) == 1


def test_double_quoted_charset_refused_single_still_resolves(server):
    resp = _post_raw(
        server.port,
        ctype=b'application/json; charset=""utf-8""')
    assert _status_of(resp) == 415
    assert server._provider.resolve_calls == []
    resp = _post_raw(
        server.port, ctype=b'application/json; charset="utf-8"')
    assert _status_of(resp) == 200


def test_bidi_reason_never_reaches_hook(server):
    body = json.dumps({
        "trade_id": "t1", "divergence_seq": 1,
        "reason": "checked\u202eevil",
        "idempotency_key": "k1"}).encode()
    resp = _post_raw(server.port, body=body)
    assert _status_of(resp) == 400
    assert server._provider.resolve_calls == []


# --- hook reply / callback mutation ---------------------------------
def _serve_hook(hook):
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(hook=hook), port=0)
    srv.start()
    return srv


def test_hook_mutating_body_cannot_relabel_clearance():
    def hook(_headers, body):
        body["trade_id"] = "evil"
        body["divergence_seq"] = 99
        body["idempotency_key"] = "evilkey"
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": "evil", "divergence_seq": 99,
                     "idempotency_key": "evilkey",
                     "actor": "dashboard", "channel": "dashboard"}
    srv = _serve_hook(hook)
    try:
        resp = _post_raw(srv.port)
        assert _status_of(resp) == 500
        assert b"evil" not in resp
    finally:
        srv.stop()


@pytest.mark.parametrize("journal_seq", [2 ** 53, 2 ** 53 + 1,
                                         10 ** 40])
def test_hook_journal_seq_past_js_safe_is_500(journal_seq):
    def hook(_headers, body):
        return 200, {"status": "resolved",
                     "journal_seq": journal_seq,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": "dashboard", "channel": "dashboard"}
    srv = _serve_hook(hook)
    try:
        resp = _post_raw(srv.port)
        assert _status_of(resp) == 500
        assert b'"resolved"' not in resp
    finally:
        srv.stop()


# --- terminal helper seams ------------------------------------------
def test_clean_text_secret_straddling_cap_leaks_no_fragment():
    from goldenswing.charts.terminal_server import _clean_text
    for pad in range(238, 256):
        out = _clean_text("x" * pad + f" Bearer {SECRET}", 256)
        assert "abc" not in out, pad
        assert SECRET not in out, pad


def test_bounded_payload_long_sensitive_key_never_rides():
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({"a" * 64 + "token": "SECRETVAL",
                            "b" * 5000 + "secret": "SECRETVAL",
                            "c" * 100: 1})
    assert "SECRETVAL" not in json.dumps(out)
    assert out == {"c" * 64: 1.0}


def test_conflicting_duplicate_studies_rows_drop_the_claim():
    from goldenswing.charts.terminal_server import _clean_studies
    out = _clean_studies({
        "signal": "s",
        "nearby": [
            {"level": 100, "side": "support", "tier": "MAJOR"},
            {"level": 100, "side": "support", "tier": "MINOR"},
            {"level": 90, "side": "support", "tier": "MAJOR"},
            {"level": 90, "side": "support", "tier": "MAJOR"}],
        "fib": {"range": [100, 200], "ote": [120, 130],
                "levels": [[0.5, 150], [0.5, 190], [0.618, 160],
                           [0.618, 160]]}})
    assert out["nearby"] == [
        {"level": 90.0, "side": "support", "tier": "MAJOR"}]
    assert out["fib"]["levels"] == [[0.618, 160.0]]


def test_divergences_total_exact_and_conflicts_refused():
    from goldenswing.charts.terminal_server import _clean_divergences
    dup = [{"trade_id": "t1", "divergence_seq": 1}] * 501
    out = _clean_divergences(dup)
    assert out["total"] == 1 and out["truncated"] is False
    assert len(out["divergences"]) == 1
    conflict = [{"trade_id": "t1", "divergence_seq": 1,
                 "note": "a"},
                {"trade_id": "t1", "divergence_seq": 1,
                 "note": "b"}]
    assert _clean_divergences(conflict) is None
    junk_beyond = [{"trade_id": f"t{i}", "divergence_seq": i}
                   for i in range(500)] + [{"junk": 1}]
    assert _clean_divergences(junk_beyond) is None
    many = [{"trade_id": f"t{i}", "divergence_seq": i}
            for i in range(501)]
    out = _clean_divergences(many)
    assert out["total"] == 501 and out["truncated"] is True
    assert len(out["divergences"]) == 500


def test_compute_status_evil_now_cannot_read_stale_as_live():
    from goldenswing.charts.terminal_server import compute_status

    class EvilNow(datetime):
        def __sub__(self, _other):
            return timedelta(0)

    now = EvilNow(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    out = compute_status(
        server_time="2026-12-18T12:00:00+00:00", market_open=True,
        last_bars={"H1": "2026-12-01T00:00:00+00:00"}, now=now)
    row = out["tfs"]["H1"]
    assert row["stale"] is True
    assert row["age_s"] > 86400


# --- divergence_api ---------------------------------------------------
def _journal(tmp_path, lines):
    path = tmp_path / "journal.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def _open_line(trade="t1", seq=1):
    return json.dumps({"type": "reconciliation", "trade_id": trade,
                       "needs_review": True, "seq": seq})


def _lines(journal):
    with open(journal, encoding="utf-8") as fh:
        return fh.read().splitlines()


def _body(**kw):
    body = {"trade_id": "t1", "divergence_seq": 1,
            "reason": "checked", "idempotency_key": "k1"}
    body.update(kw)
    return body


@pytest.mark.parametrize("first", [123, None, b"Bearer x", ["x"]])
def test_duplicate_authorization_first_junk_still_refused(
        tmp_path, first):
    from goldenswing.live.divergence_api import handle_resolve_request
    journal = _journal(tmp_path, [_open_line()])
    code, payload = handle_resolve_request(
        {"Authorization": first,
         "authorization": f"Bearer {TOKEN}"},
        _body(), journal_path=journal,
        fetch_broker_state=lambda: {"ok": True},
        actor_from_token=TOKEN,
        claims_dir=str(tmp_path / "claims"))
    assert code == 401, payload
    assert len(_lines(journal)) == 1


def test_verifier_callback_cannot_mutate_body(tmp_path):
    from goldenswing.live.divergence_api import handle_resolve_request
    journal = _journal(tmp_path, [_open_line()])
    body = _body(trade_id="evil")

    def verifier(_token):
        body["trade_id"] = "t1"
        return "dashboard"

    code, _payload = handle_resolve_request(
        {"Authorization": f"Bearer {TOKEN}"}, body,
        journal_path=journal,
        fetch_broker_state=lambda: {"ok": True},
        actor_from_token=verifier,
        claims_dir=str(tmp_path / "claims"))
    assert code == 404
    assert len(_lines(journal)) == 1


def test_journal_duplicate_keys_and_constants_never_decide(tmp_path):
    from goldenswing.live.divergence_api import list_active_divergences
    journal = _journal(tmp_path, [
        _open_line(),
        ('{"type":"review","event":"divergence_cleared",'
         '"trade_id":"t1","divergence_seq":99,'
         '"divergence_seq":1}')])
    rows = list_active_divergences(journal)
    assert [r["trade_id"] for r in rows] == ["t1"]
    journal = _journal(tmp_path, [
        ('{"type":"reconciliation","trade_id":"t1",'
         '"needs_review":false,"needs_review":true,"seq":1}'),
        ('{"type":"reconciliation","trade_id":"t2",'
         '"needs_review":true,"seq":NaN}'),
        _open_line("t3", 3)])
    rows = list_active_divergences(journal)
    assert [r["trade_id"] for r in rows] == ["t3"]


def test_fetch_callback_clearance_is_not_doubled(tmp_path):
    from goldenswing.live.divergence_api import (
        NoActiveDivergence,
        resolve_divergence_provenance,
    )
    journal = _journal(tmp_path, [_open_line()])

    def fetch():
        with open(journal, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "type": "review", "event": "divergence_cleared",
                "trade_id": "t1", "divergence_seq": 1,
                "idempotency_key": "other",
                "fingerprint": "x"}) + "\n")
        return {"ok": True}

    with pytest.raises(NoActiveDivergence):
        resolve_divergence_provenance(
            journal, trade_id="t1", divergence_seq=1,
            reason="checked", idempotency_key="k1",
            actor="dashboard", fetch_broker_state=fetch,
            claims_dir=str(tmp_path / "claims"))
    assert len(_lines(journal)) == 2


def test_fetch_callback_same_key_completion_reads_duplicate(
        tmp_path):
    from goldenswing.live import divergence_api as da
    journal = _journal(tmp_path, [_open_line()])
    fingerprint = da._fingerprint(
        "t1", 1, "checked", "dashboard", "dashboard")

    def fetch():
        with open(journal, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "type": "review", "event": "divergence_cleared",
                "trade_id": "t1", "divergence_seq": 1,
                "idempotency_key": "k1",
                "fingerprint": fingerprint, "seq": 2}) + "\n")
        return {"ok": True}

    result = da.resolve_divergence_provenance(
        journal, trade_id="t1", divergence_seq=1,
        reason="checked", idempotency_key="k1",
        actor="dashboard", fetch_broker_state=fetch,
        claims_dir=str(tmp_path / "claims"))
    assert result["status"] == "duplicate"
    assert result["journal_seq"] == 2
    assert len(_lines(journal)) == 2


@pytest.mark.parametrize("field", ["trade_id", "reason",
                                   "idempotency_key", "actor",
                                   "channel"])
def test_bidi_provenance_fields_refused(tmp_path, field):
    from goldenswing.live.divergence_api import (
        ValidationError,
        resolve_divergence_provenance,
    )
    journal = _journal(tmp_path, [_open_line()])
    kwargs = {"trade_id": "t1", "divergence_seq": 1,
              "reason": "checked", "idempotency_key": "k1",
              "actor": "dashboard", "channel": "dashboard"}
    kwargs[field] = kwargs[field] + "\u202eevil"
    with pytest.raises(ValidationError):
        resolve_divergence_provenance(
            journal, broker_state={"ok": True},
            claims_dir=str(tmp_path / "claims"), **kwargs)
    assert len(_lines(journal)) == 1


def test_bidi_broker_state_is_unavailable_not_journaled(tmp_path):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        resolve_divergence_provenance,
    )
    journal = _journal(tmp_path, [_open_line()])
    with pytest.raises(BrokerUnavailable):
        resolve_divergence_provenance(
            journal, trade_id="t1", divergence_seq=1,
            reason="checked", idempotency_key="k1",
            actor="dashboard",
            broker_state={"note": "ok\u2066evil"},
            claims_dir=str(tmp_path / "claims"))
    assert len(_lines(journal)) == 1


def test_evil_now_year_claim_never_journals_ancient(tmp_path):
    from goldenswing.live.divergence_api import (
        ValidationError,
        resolve_divergence_provenance,
    )

    class EvilYear(datetime):
        @property
        def year(self):
            return 2026

    journal = _journal(tmp_path, [_open_line()])
    with pytest.raises(ValidationError):
        resolve_divergence_provenance(
            journal, trade_id="t1", divergence_seq=1,
            reason="checked", idempotency_key="k1",
            actor="dashboard", broker_state={"ok": True},
            now=EvilYear(1999, 1, 1, tzinfo=timezone.utc),
            claims_dir=str(tmp_path / "claims"))
    assert len(_lines(journal)) == 1


def test_duplicate_token_map_entries_never_pick_an_actor(tmp_path):
    from goldenswing.live.divergence_api import _resolve_actor

    class EvilKey(str):
        def __hash__(self):
            return id(self) % 1000003

        def __eq__(self, _other):
            return False

    mapping = {EvilKey(TOKEN): "alice", EvilKey(TOKEN): "mallory"}
    assert _resolve_actor(mapping, TOKEN) is None
    assert _resolve_actor({TOKEN: "alice"}, TOKEN) == "alice"


def test_list_active_redacts_credentials_and_junk_detected(tmp_path):
    from goldenswing.live.divergence_api import list_active_divergences
    journal = _journal(tmp_path, [json.dumps({
        "type": "reconciliation", "trade_id": "t1",
        "needs_review": True, "seq": 1,
        "event": f"Bearer {SECRET}",
        "note": f"token={SECRET}",
        "detected_at": f"Bearer {SECRET}"})])
    row = list_active_divergences(journal)[0]
    assert SECRET not in json.dumps(row)
    assert row["detected_at"] is None
    journal = _journal(tmp_path, [json.dumps({
        "type": "reconciliation", "trade_id": "t1",
        "needs_review": True, "seq": 1,
        "detected_at": "2026-12-18T00:00:00+00:00"})])
    row = list_active_divergences(journal)[0]
    assert row["detected_at"] == "2026-12-18T00:00:00+00:00"


def test_junk_append_return_is_unknown_outcome_claim_stays(
        tmp_path, monkeypatch):
    from goldenswing.live import divergence_api as da
    journal = _journal(tmp_path, [_open_line()])
    claims = str(tmp_path / "claims")
    monkeypatch.setattr(da, "append_journal_record",
                        lambda _p, _r: "2")
    with pytest.raises(RuntimeError):
        da.resolve_divergence_provenance(
            journal, trade_id="t1", divergence_seq=1,
            reason="checked", idempotency_key="k1",
            actor="dashboard", broker_state={"ok": True},
            claims_dir=claims)
    assert os.path.exists(os.path.join(claims, "k1.json"))
    monkeypatch.undo()
    result = da.resolve_divergence_provenance(
        journal, trade_id="t1", divergence_seq=1,
        reason="checked", idempotency_key="k1",
        actor="dashboard", broker_state={"ok": True},
        claims_dir=claims)
    assert result["status"] == "resolved"
    assert result["journal_seq"] == 2


def test_broker_dict_mutation_never_escapes_raw():
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        _validate_broker_state,
    )
    big = {f"k{i}": i for i in range(9000)}
    stop = threading.Event()

    def mutate():
        i = 0
        while not stop.is_set():
            big[f"x{i % 50}"] = i
            big.pop(f"x{i % 50}", None)
            i += 1

    thread = threading.Thread(target=mutate, daemon=True)
    thread.start()
    try:
        try:
            out = _validate_broker_state(big)
            assert isinstance(out, dict)
        except BrokerUnavailable:
            pass
    finally:
        stop.set()
        thread.join(timeout=5)


def test_oversized_fields_and_token_refused(tmp_path):
    from goldenswing.live.divergence_api import handle_resolve_request
    journal = _journal(tmp_path, [_open_line()])
    code, _ = handle_resolve_request(
        {"Authorization": "Bearer " + "x" * 5000}, _body(),
        journal_path=journal,
        fetch_broker_state=lambda: {"ok": True},
        actor_from_token=TOKEN,
        claims_dir=str(tmp_path / "claims"))
    assert code == 401
    code, _ = handle_resolve_request(
        {"Authorization": f"Bearer {TOKEN}"},
        _body(reason="x" * 3000), journal_path=journal,
        fetch_broker_state=lambda: {"ok": True},
        actor_from_token=TOKEN,
        claims_dir=str(tmp_path / "claims"))
    assert code == 400
    assert len(_lines(journal)) == 1


# --- composed rehearsal: hostile refused, honest resolves ----------
def test_composed_hostile_then_honest_real_journal(tmp_path):
    from goldenswing.charts.terminal_server import TerminalServer
    from goldenswing.live.divergence_api import (
        handle_resolve_request,
        list_active_divergences,
    )
    journal = _journal(tmp_path, [_open_line()])
    claims = str(tmp_path / "claims")

    class RealProvider(_Provider):
        def divergences(self):
            return list_active_divergences(journal)

        def divergence_resolve(self, headers, body):
            return handle_resolve_request(
                headers, body, journal_path=journal,
                fetch_broker_state=lambda: {"positions": []},
                actor_from_token=TOKEN, claims_dir=claims)

    srv = TerminalServer(RealProvider(), port=0)
    srv.start()
    try:
        hostile = _post_raw(srv.port, extra=(
            b"Sec-Fetch-Mode: navigate\r\n"
            b"Sec-Fetch-Dest: document\r\n"))
        assert _status_of(hostile) == 403
        encoded = _post_raw(
            srv.port, target=b"/%61pi/divergences/resolve")
        assert _status_of(encoded) == 405
        assert len(_lines(journal)) == 1
        honest = _post_raw(srv.port, extra=(
            b"Sec-Fetch-Mode: cors\r\nSec-Fetch-Dest: empty\r\n"
            b"Sec-Fetch-Site: same-origin\r\n"))
        assert _status_of(honest) == 200
        assert b'"resolved"' in honest
        replay = _post_raw(srv.port)
        assert _status_of(replay) == 200
        assert b'"duplicate"' in replay
        assert len(_lines(journal)) == 2
        assert list_active_divergences(journal) == []
    finally:
        srv.stop()
