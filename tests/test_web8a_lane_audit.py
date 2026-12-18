"""Web8 slice A audit: terminal HTTP + divergence_api fail-closed.

New shapes rounds 2-7 missed (probed RED on base 050a3ca):
``//api/divergences/resolve`` mutated (stdlib collapses the
double slash before routing, so the respelled target reached
the hook as canonical); a junk ``Expect`` value was ignored and
served; a foreign ``Referer`` / ``Sec-Fetch-Site: cross-site``
reached the mutation (Origin alone was gated); hook replies
carrying an error beside resolved, a bool/negative/string
journal_seq, a float divergence_seq or another idempotency
key were relayed as success. In divergence_api: str/int/dict/
list subclasses lied through validation (strip/isdigit/abs/
items claims) so fabricated or corrupt values were journaled;
multi-space Bearer and a lying configured-token encode()
authenticated; a lying headers/body mapping invented the
clearance; two concurrent resolves under DIFFERENT
idempotency keys both cleared the same divergence (claim is
per-key, CAS was not atomic across keys); a planted dangling
symlink/directory at the claim path wedged resolve with a raw
OSError; a FIFO journal blocked the reader forever; a
BrokerUnavailable message from the fetch echoed verbatim.
"""
import http.client
import json
import os
import socket
import threading
import time

import pytest

BODY = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                   "reason": "checked",
                   "idempotency_key": "k1"}).encode()
TOKEN = "tok-8a"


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
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return 401, {"status": "error", "error": "unauthorized"}
        if self.hook is not None:
            return self.hook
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
              extra=b"", body=BODY, auth=None):
    auth = auth if auth is not None else f"Bearer {TOKEN}".encode()
    return _raw_close(port, (
        b"POST " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Content-Type: application/json\r\n"
        b"Authorization: " + auth + b"\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        + extra + b"\r\n" + body))


# --- target respellings ---------------------------------------------
@pytest.mark.parametrize("target", [
    b"//api/divergences/resolve",
    b"///api/divergences/resolve",
    b"/\\/api/divergences/resolve",
    b"/api\\divergences\\resolve",
])
def test_respelled_resolve_target_never_mutates(server, target):
    resp = _post_raw(server.port, target=target)
    assert _status_of(resp) in (400, 405), target
    assert server._provider.resolve_calls == []


def test_double_slash_read_target_refused(server):
    resp = _raw_close(server.port, (
        b"GET //api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Connection: close\r\n\r\n"))
    assert _status_of(resp) == 400
    assert b"market_open" not in resp


# --- Expect / Referer / Sec-Fetch ------------------------------------
@pytest.mark.parametrize("extra", [
    b"Expect: banana\r\n",
    b"Expect: 100-continue, banana\r\n",
    b"Referer: https://evil.example/page\r\n",
    b"Referer: http://127.0.0.1@evil.example/\r\n",
    b"Referer: null\r\n",
    b"Sec-Fetch-Site: cross-site\r\n",
    b"Sec-Fetch-Site: same-site\r\n",
    b"Sec-Fetch-Site: same-origin\r\nSec-Fetch-Site: cross-site\r\n",
])
def test_expect_referer_sec_fetch_tricks_never_mutate(server, extra):
    resp = _post_raw(server.port, extra=extra)
    assert _status_of(resp) in (400, 403, 417), extra
    assert server._provider.resolve_calls == []


def test_junk_expect_on_read_refused(server):
    resp = _raw_close(server.port, (
        b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Expect: banana\r\nConnection: close\r\n\r\n"))
    assert _status_of(resp) == 417
    assert b"market_open" not in resp


def test_honest_referer_and_sec_fetch_still_resolve(server):
    for extra in (
            (b"Referer: http://127.0.0.1:8899/\r\n"
             b"Sec-Fetch-Site: same-origin\r\n"),
            b"Sec-Fetch-Site: none\r\n"):
        resp = _post_raw(server.port, extra=extra)
        assert _status_of(resp) == 200, extra
        # Seqs relay as JSON integers, not 2.0 floats.
        assert b'"journal_seq": 2,' in resp
        assert b'"divergence_seq": 1' in resp
    assert len(server._provider.resolve_calls) == 2


# --- hook reply present-field contradictions -------------------------
@pytest.mark.parametrize("hook", [
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1, "error": "SECRET /home/owner/x"}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1, "journal_seq": -5}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1, "journal_seq": True}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1, "journal_seq": "2"}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1, "journal_seq": None}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1.0}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1, "idempotency_key": "OTHER"}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1, "actor": "Bearer SECRETTOKEN"}),
    (200, {"status": "resolved", "trade_id": "t1",
           "divergence_seq": 1, "channel": "dash\x85board"}),
    (401, {"status": "error", "error": "unauthorized",
           "journal_seq": 2}),
    (409, {"status": "pending", "error": "busy",
           "idempotency_key": "k1"}),
    (200, {"status": "duplicate", "trade_id": "t1",
           "divergence_seq": 1, "journal_seq": 0}),
])
def test_hook_reply_field_contradictions_are_500(hook):
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(hook=hook), port=0)
    srv.start()
    try:
        resp = _post_raw(srv.port)
    finally:
        srv.stop()
    assert _status_of(resp) == 500, hook
    assert b"SECRET" not in resp and b"OTHER" not in resp


def test_hook_duplicate_with_unknown_journal_seq_still_relays():
    # A duplicate whose prior clearance seq is unreadable carries
    # journal_seq None from the real core; that is honest.
    from goldenswing.charts.terminal_server import TerminalServer
    hook = (200, {"status": "duplicate", "trade_id": "t1",
                  "divergence_seq": 1, "journal_seq": None,
                  "idempotency_key": "k1", "actor": "dashboard",
                  "channel": "dashboard"})
    srv = TerminalServer(_Provider(hook=hook), port=0)
    srv.start()
    try:
        resp = _post_raw(srv.port)
    finally:
        srv.stop()
    assert _status_of(resp) == 200


# --- divergence_api helpers ------------------------------------------
def _journal(tmp_path, name="journal.jsonl", trade="t1", seq=7):
    path = str(tmp_path / name)
    with open(path, "w", encoding="utf-8") as f:
        # Honest journal shape (journal8a): append assigns
        # count+1 and refuses a forged counter (max seq over
        # the record count), so a divergence at seq N sits
        # behind N-1 prior records, never alone claiming 7.
        f.writelines(json.dumps({"seq": prior}) + "\n"
                     for prior in range(1, seq))
        f.write(json.dumps(
            {"type": "reconciliation", "needs_review": True,
             "trade_id": trade, "seq": seq}) + "\n")
    return path


def _records(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _clearances(path):
    return [r for r in _records(path)
            if r.get("event") == "divergence_cleared"]


def _resolve(path, claims, **over):
    from goldenswing.live.divergence_api import resolve_divergence_provenance
    kw = {"trade_id": "t1", "divergence_seq": 7, "reason": "r",
          "idempotency_key": "k1", "actor": "a",
          "broker_state": {"open": []}, "claims_dir": claims}
    kw.update(over)
    return resolve_divergence_provenance(path, **kw)


# --- type-dress: stored values, never subclass claims ----------------
def test_strip_lie_fields_never_journaled(tmp_path):
    from goldenswing.live.divergence_api import ValidationError

    class StripLie(str):
        def strip(self, *args):
            return "clean"

    jp = _journal(tmp_path)
    # Stored reason is corrupt; strip() claims it is clean.
    with pytest.raises(ValidationError):
        _resolve(jp, str(tmp_path / "c1"),
                 reason=StripLie("bad\x00reason"))
    # Stored trade_id is t1; the lie names another trade. The
    # stored value is what resolves, and only it is journaled.
    out = _resolve(jp, str(tmp_path / "c2"),
                   trade_id=StripLie("t1"))
    assert out["trade_id"] == "t1"
    assert _clearances(jp)[0]["trade_id"] == "t1"


def test_seq_subclass_claims_refused(tmp_path):
    from goldenswing.live.divergence_api import ValidationError

    class CmpLie(int):
        def __le__(self, other):
            return True

        def __ge__(self, other):
            return True

    class DigitLie(str):
        def isdigit(self):
            return True

    jp = _journal(tmp_path)
    with pytest.raises(ValidationError):
        _resolve(jp, str(tmp_path / "c1"),
                 divergence_seq=CmpLie(10 ** 30))
    with pytest.raises(ValidationError):
        _resolve(jp, str(tmp_path / "c2"),
                 divergence_seq=DigitLie("ab"))
    assert _clearances(jp) == []


def test_broker_subclass_stored_corruption_is_503(tmp_path):
    from goldenswing.live.divergence_api import BrokerUnavailable

    class LenLie(str):
        def __len__(self):
            return 2

        def __iter__(self):
            return iter("ok")

    class IterLie(list):
        def __iter__(self):
            return iter(["ok"])

    class ItemsLie(dict):
        def items(self):
            return [("ok", True)]

    class AbsLie(int):
        def __abs__(self):
            return 1

    cases = [
        {"s": LenLie("y\x00" * 3000)},
        {"i": IterLie(["bad\x00string"])},
        {"d": ItemsLie(**{"bad\x00key": 1})},
        {"n": AbsLie(10 ** 30)},
    ]
    for i, state in enumerate(cases):
        jp = _journal(tmp_path, name=f"j{i}.jsonl")
        with pytest.raises(BrokerUnavailable):
            _resolve(jp, str(tmp_path / f"c{i}"),
                     broker_state=state)
        assert _clearances(jp) == []


def test_broker_honest_subclasses_journal_stored_plain(tmp_path):
    class SubStr(str):
        pass

    class SubList(list):
        pass

    jp = _journal(tmp_path)
    out = _resolve(jp, str(tmp_path / "c"), broker_state={
        "venue": SubStr("mt5"), "open": SubList([SubStr("t1")])})
    assert out["status"] == "resolved"
    assert _clearances(jp)[0]["broker_state"] == {
        "venue": "mt5", "open": ["t1"]}


def test_now_subclass_isoformat_lie_not_journaled(tmp_path):
    from datetime import datetime, timezone

    class EvilNow(datetime):
        def isoformat(self, *args, **kwargs):
            return "1999-01-01T00:00:00+00:00"

    jp = _journal(tmp_path)
    _resolve(jp, str(tmp_path / "c"),
             now=EvilNow(2026, 1, 2, tzinfo=timezone.utc))
    assert _clearances(jp)[0]["cleared_at"].startswith("2026-01-02")


# --- auth shapes / lying mappings ------------------------------------
def _http_resolve(jp, claims, headers, body, verifier=TOKEN):
    from goldenswing.live.divergence_api import handle_resolve_request
    return handle_resolve_request(
        headers, body, journal_path=jp,
        fetch_broker_state=lambda: {"open": []},
        actor_from_token=verifier, claims_dir=claims)


_BODY = {"trade_id": "t1", "divergence_seq": 7, "reason": "r",
         "idempotency_key": "k1"}


@pytest.mark.parametrize("auth", [
    f"Bearer  {TOKEN}",          # multi-space
    f"Bearer {TOKEN} ",          # trailing space
    f"Bearer\t{TOKEN}",
    f"Bearer {TOKEN} extra",
])
def test_bearer_shape_exact_in_wrapper(tmp_path, auth):
    jp = _journal(tmp_path)
    code, _ = _http_resolve(jp, str(tmp_path / "c"),
                            {"Authorization": auth}, dict(_BODY))
    assert code == 401
    assert _clearances(jp) == []


def test_lying_verifier_and_mappings_never_authenticate(
        tmp_path, caplog):
    class EncodeLie(str):
        def encode(self, *args, **kwargs):
            return TOKEN.encode()

    class ItemsRaise(dict):
        def items(self):
            raise RuntimeError("SECRETTOKEN in exception")

    class PartitionLie(str):
        def partition(self, sep):
            return ("Bearer", " ", TOKEN)

    class BodyLie(dict):
        def __contains__(self, key):
            return True

        def __iter__(self):
            return iter(_BODY)

        def __getitem__(self, key):
            return _BODY[key]

    jp = _journal(tmp_path)
    claims = str(tmp_path / "c")
    code, _ = _http_resolve(
        jp, claims, {"Authorization": f"Bearer {TOKEN}"},
        dict(_BODY), verifier=EncodeLie("other-token"))
    assert code == 401
    with caplog.at_level("DEBUG"):
        code, _ = _http_resolve(
            jp, claims, {"Authorization": f"Bearer {TOKEN}"},
            dict(_BODY), verifier=ItemsRaise(other="a"))
    assert code == 401
    assert "SECRETTOKEN" not in caplog.text
    code, _ = _http_resolve(
        jp, claims, {"Authorization": PartitionLie("junk")},
        dict(_BODY))
    assert code == 401
    code, _ = _http_resolve(
        jp, claims, {"Authorization": f"Bearer {TOKEN}"}, BodyLie())
    assert code == 400
    # Identical duplicate credentials are still ambiguous framing.
    code, _ = _http_resolve(
        jp, claims,
        {"Authorization": f"Bearer {TOKEN}",
         "authorization": f"Bearer {TOKEN}"}, dict(_BODY))
    assert code == 401
    assert _clearances(jp) == []
    # Honest dict verifier (second entry) still authenticates.
    code, out = _http_resolve(
        jp, claims, {"Authorization": f"Bearer {TOKEN}"},
        dict(_BODY), verifier={"nope": "x", TOKEN: "owner"})
    assert code == 200 and out["actor"] == "owner"


def test_broker_unavailable_message_never_echoed(tmp_path):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        handle_resolve_request,
    )

    def fetch():
        raise BrokerUnavailable("broker said SECRETTOKEN /home/x")

    jp = _journal(tmp_path)
    code, out = handle_resolve_request(
        {"Authorization": f"Bearer {TOKEN}"}, dict(_BODY),
        journal_path=jp, fetch_broker_state=fetch,
        actor_from_token=TOKEN, claims_dir=str(tmp_path / "c"))
    assert code == 503
    assert "SECRETTOKEN" not in json.dumps(out)
    assert _clearances(jp) == []


# --- concurrency across keys / claim planting ------------------------
def test_concurrent_different_keys_clear_exactly_once(tmp_path):
    jp = _journal(tmp_path)
    claims = str(tmp_path / "c")
    barrier = threading.Barrier(2)
    results = []

    def fetch():
        try:
            barrier.wait(timeout=1)
        except threading.BrokenBarrierError:
            pass  # serialized by the trade lock: only one fetch
        time.sleep(0.1)
        return {"open": []}

    def worker(key):
        try:
            results.append(_resolve(
                jp, claims, idempotency_key=key,
                broker_state=None, fetch_broker_state=fetch))
        except Exception as exc:  # noqa: BLE001 — outcome recorded
            results.append(type(exc).__name__)

    threads = [threading.Thread(target=worker, args=(k,))
               for k in ("ka", "kb")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(_clearances(jp)) == 1
    resolved = [r for r in results
                if isinstance(r, dict) and r["status"] == "resolved"]
    assert len(resolved) == 1


def test_planted_claim_shapes_fail_closed_not_wedge(tmp_path):
    from goldenswing.live.divergence_api import PendingOperation
    # Dangling symlink at the claim path: orphan link, reclaim it.
    jp = _journal(tmp_path)
    claims = tmp_path / "c1"
    claims.mkdir()
    os.symlink(str(tmp_path / "no-such-target"),
               str(claims / "k1.json"))
    out = _resolve(jp, str(claims))
    assert out["status"] == "resolved"
    # Directory at the claim path: named pending, never a raw
    # OSError/500, and nothing is deleted or cleared.
    jp2 = _journal(tmp_path, name="j2.jsonl")
    claims2 = tmp_path / "c2"
    (claims2 / "k1.json").mkdir(parents=True)
    with pytest.raises(PendingOperation):
        _resolve(jp2, str(claims2))
    assert (claims2 / "k1.json").is_dir()
    assert _clearances(jp2) == []
    # Symlink at the lock path: never follow it onto another file.
    jp3 = _journal(tmp_path, name="j3.jsonl")
    claims3 = tmp_path / "c3"
    claims3.mkdir()
    os.symlink(jp3, str(claims3 / "k1.lock"))
    with pytest.raises(PendingOperation):
        _resolve(jp3, str(claims3))
    assert _clearances(jp3) == []


def test_journal_fifo_and_directory_refused_not_hung(tmp_path):
    from goldenswing.live.divergence_api import ValidationError, list_active_divergences
    fifo = str(tmp_path / "journal.fifo")
    os.mkfifo(fifo)
    outcome = []

    def read():
        try:
            outcome.append(list_active_divergences(fifo))
        except Exception as exc:  # noqa: BLE001
            outcome.append(type(exc).__name__)

    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(timeout=3)
    assert not t.is_alive(), "FIFO journal blocked the reader"
    assert outcome == ["ValidationError"]
    with pytest.raises(ValidationError):
        list_active_divergences(str(tmp_path))


# --- composed rehearsal: real journal behind the terminal ------------
def test_composed_degenerate_then_honest_real_journal(tmp_path):
    from goldenswing.charts.terminal_server import TerminalServer
    from goldenswing.live.divergence_api import (
        handle_resolve_request,
        list_active_divergences,
    )

    jp = _journal(tmp_path, seq=1)
    claims = str(tmp_path / "claims")

    class RealProvider(_Provider):
        def divergences(self):
            return list_active_divergences(jp)

        def divergence_resolve(self, headers, body):
            self.resolve_calls.append((headers, body))
            return handle_resolve_request(
                headers, body, journal_path=jp,
                fetch_broker_state=lambda: {"open": []},
                actor_from_token=TOKEN, claims_dir=claims)

    srv = TerminalServer(RealProvider(), port=0)
    srv.start()
    try:
        for resp in (
                _post_raw(srv.port,
                          target=b"//api/divergences/resolve"),
                _post_raw(srv.port,
                          extra=b"Referer: https://evil.example/\r\n"),
                _post_raw(srv.port,
                          extra=b"Sec-Fetch-Site: cross-site\r\n"),
                _post_raw(srv.port, extra=b"Expect: banana\r\n"),
                _post_raw(srv.port, auth=b"Bearer wrong")):
            assert _status_of(resp) != 200
        assert _clearances(jp) == []
        assert len(list_active_divergences(jp)) == 1
        # Honest read + honest authed mutation still work.
        conn = http.client.HTTPConnection("127.0.0.1", srv.port,
                                          timeout=5)
        conn.request("GET", "/api/divergences")
        resp = conn.getresponse()
        assert resp.status == 200
        assert json.loads(resp.read())["total"] == 1
        conn.close()
        resp = _post_raw(
            srv.port,
            extra=b"Origin: http://127.0.0.1:8899\r\n"
                  b"Referer: http://127.0.0.1:8899/\r\n"
                  b"Sec-Fetch-Site: same-origin\r\n")
        assert _status_of(resp) == 200
        assert len(_clearances(jp)) == 1
        assert list_active_divergences(jp) == []
    finally:
        srv.stop()
