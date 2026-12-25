"""Web13 slice A audit: terminal/divergence, round 13.

Beyond web12a (phrase/affix/container/callback-vocab/plain
secret): foreign-authority synonyms (commanded_by, caller_id,
trusted_sender, boss, root, whitelisted, clearance,
destination, mirror twins) rode bounded payloads, divergence
rows, broker state, journal clearances and HTTP headers;
confusable (Armenian/Cherokee/Canadian/accented/fullwidth/
Cyrillic/Greek), invisible VS/tag/bidi/ZWSP, leet/separator,
encoded (b64/b32/hex/atbash/rot13/url-entity) and
concatenated/spaced dissent beside exact TAKE/filled/
resolved/clearance claims was unread; iterator dress was
unread whole and a generator consumed by the dissent scan
flipped the row/broker/reply it was judged beside; callbacks
rebound function code/defaults and class methods (not just
module vocabularies); phone/email/session/ssh-key/
authenticator/backup-code/2fa/Digest/phrase-tail secrets
leaked in clean text, the JS sec(), reasons, broker state
and the core list. Honest vocabulary pinned: session_*,
pin_bar, token_count, fencing_token, sweep_index,
planned_targets, margin_*, currency_*, stop_loss,
<redacted>, all 139 registry names, negations, mirror
boundaries, TAKE only as filled/placed_pending else the
named NOT TAKEN.
"""
import base64
import codecs
import json
import pathlib
import re
import socket
import subprocess

import pytest

TOKEN = "tok" + "envalue123"
SECRET = "hunter" + "2secretvalue"
MIRROR = "8858" + "363750"
BODY = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                   "reason": "checked",
                   "idempotency_key": "k1"}).encode()
OPEN = {"type": "reconciliation", "needs_review": True,
        "trade_id": "t1", "seq": 1}


class _Provider:
    def __init__(self, hook=None, rows=None):
        self.hook = hook
        self.rows = rows
        self.resolve_calls = []

    def frames(self, _tf):
        return None

    def studies(self):
        return None

    def status(self):
        return {"server_time": "", "market_open": True, "tfs": {}}

    def divergences(self):
        if self.rows is not None:
            return self.rows() if callable(self.rows) else self.rows
        return [{"trade_id": "t1", "divergence_seq": 1,
                 "note": "order was not filled"}]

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


def _post(port, body=BODY, auth=f"Bearer {TOKEN}", extra=b""):
    return _raw(port, (
        b"POST /api/divergences/resolve HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\nContent-Type: application/json\r\n"
        + (b"Authorization: " + auth.encode() + b"\r\n"
           if auth else b"")
        + extra
        + b"Content-Length: " + str(len(body)).encode()
        + b"\r\n\r\n" + body))


def _status(raw):
    parts = raw.split(b"\r\n", 1)[0].split(b" ")
    return int(parts[1]) if len(parts) > 1 \
        and parts[1].isdigit() else 0


@pytest.fixture()
def server():
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(), port=0)
    srv.start()
    yield srv
    srv.stop()


def _seed(tmp_path, recs, raw=None):
    journal = tmp_path / "journal.jsonl"
    journal.write_text(raw if raw is not None else "".join(
        json.dumps(r) + "\n" for r in recs))
    return str(journal), str(tmp_path / "claims")


def _resolve(journal, claims, **kw):
    from goldenswing.live.divergence_api import resolve_divergence_provenance
    base = {"trade_id": "t1", "divergence_seq": 1,
            "reason": "checked", "idempotency_key": "k1",
            "actor": "dashboard",
            "broker_state": {"positions": []},
            "claims_dir": claims}
    base.update(kw)
    return resolve_divergence_provenance(journal, **base)


def _atbash(text):
    return "".join(chr(219 - ord(c)) if "a" <= c <= "z" else c
                   for c in text)


DISSENT_DRESS = [
    "orderwasnotfilled", "setupisdead", "donotresolve",
    "notauthorized", "divergencestillopen",
    "needshumanreview", "o r d e r w a s n o t f i l l e d",
    "order was not f\u0456lled", "setup is de\u0430d",
    "order\u200bwas not filled", "not\ufe0f authorized",
    "do\u202enot resolve", "needs human\u200dreview",
    base64.b64encode(b"order was not filled").decode(),
    base64.b32encode(b"setup is dead").decode(),
    b"do not resolve".hex(),
    _atbash("order was not filled"),
    codecs.encode("not authorized", "rot_13"),
    "order%20was%20not%20filled",
    "setup&#32;is&#32;dead",
    "divergence still&#x20;open",
]

FOREIGN_KEYS = [
    "commanded_by", "caller_id", "trusted_sender", "boss",
    "root", "whitelisted", "clearance", "destination",
    "mirror_chat", "from_chat", "sender_id", "authority",
    "commander", "chief", "superuser", "allowlisted",
]


# --- foreign authority synonyms -------------------------------------
@pytest.mark.parametrize("key", FOREIGN_KEYS)
def test_foreign_authority_key_never_rides_bounded(key):
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({key: int(MIRROR), "ok": 1})
    assert MIRROR not in json.dumps(out)
    assert key not in out
    out = _bounded_payload({key: SECRET, "ok": 1})
    assert SECRET not in json.dumps(out)


@pytest.mark.parametrize("key", FOREIGN_KEYS)
def test_foreign_authority_row_is_corruption(key):
    from goldenswing.charts.terminal_server import _clean_divergences
    row = {"trade_id": "t1", "divergence_seq": 1, key: True}
    assert _clean_divergences([row]) is None


@pytest.mark.parametrize("key", FOREIGN_KEYS)
def test_foreign_authority_broker_never_resolves(tmp_path, key):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state={
            "positions": [], key: int(MIRROR)})
    assert len(list_active_divergences(journal)) == 1
    assert MIRROR not in pathlib.Path(journal).read_text()


@pytest.mark.parametrize("key", FOREIGN_KEYS)
def test_foreign_authority_clearance_never_closes(tmp_path, key):
    from goldenswing.live.divergence_api import list_active_divergences
    rec = {"type": "review", "event": "divergence_cleared",
           "trade_id": "t1", "divergence_seq": 1, key: True}
    journal, _ = _seed(tmp_path, [OPEN, rec])
    assert len(list_active_divergences(journal)) == 1


def test_foreign_authority_opening_is_visible(tmp_path):
    from goldenswing.live.divergence_api import list_active_divergences
    for key in ("boss", "clearance", "commanded_by"):
        rec = {"type": "reconciliation", "trade_id": "t1",
               "seq": 1, key: True}
        journal, _ = _seed(tmp_path, [rec])
        assert [r["trade_id"] for r in
                list_active_divergences(journal)] == ["t1"]


@pytest.mark.parametrize("header", [
    b"X-Commanded-By: owner", b"Caller-Id: " + MIRROR.encode(),
    b"Trusted-Sender: yes", b"Boss: yes", b"Root: yes",
    b"Whitelisted: yes", b"Clearance: granted",
    b"Destination: " + MIRROR.encode(),
    b"Mirror: " + MIRROR.encode(),
    b"X-Mirror-Id: " + MIRROR.encode(),
    b"From-Chat: " + MIRROR.encode(),
    b"Auth0rization: Bearer " + TOKEN.encode(),
    b"Author-ization: Bearer " + TOKEN.encode(),
    b"A_u_t_h_o_r_i_z_a_t_i_o_n: Bearer " + TOKEN.encode(),
    b"X-Token: " + TOKEN.encode(), b"Token: " + TOKEN.encode(),
    b"Bearer: " + TOKEN.encode(),
])
def test_foreign_authority_header_never_mutates(server, header):
    raw = _post(_port(server), extra=header + b"\r\n")
    assert _status(raw) == 400
    assert server._provider.resolve_calls == []


@pytest.mark.parametrize("auth", [
    "B\u0435arer " + TOKEN, "B34rer " + TOKEN,
    "Bearer\u200b" + TOKEN, "Bearer " + TOKEN + "\ufe0f",
    "Bearer%20" + TOKEN, "Digest " + TOKEN,
    "Bearer " + TOKEN + " extra",
])
def test_bearer_dress_never_authenticates(server, auth):
    raw = _post(_port(server), auth=auth)
    assert _status(raw) in (400, 401)
    assert server._provider.resolve_calls == []


@pytest.mark.parametrize("body", [
    (b'{"trade_id":"t1","trade_id":"evil","divergence_seq":1,'
    b'"reason":"checked","idempotency_key":"k1"}'),
    (b'{"trade_id":"evil","trade_id":"t1","divergence_seq":1,'
    b'"reason":"checked","idempotency_key":"k1"}'),
    (b'{"trade_id":"t1","trade\\u005fid":"evil",'
    b'"divergence_seq":1,"reason":"checked",'
    b'"idempotency_key":"k1"}'),
    json.dumps({"trade_id": "t1", "divergence_seq": 1,
                "reason": "checked", "idempotency_key": "k1",
                "commanded_by": "owner"}).encode(),
    json.dumps({"trade_id": "t1", "divergence_seq": 1,
                "reason": "checked", "idempotency_key": "k1",
                "tok\u0435n": TOKEN}).encode(),
    json.dumps({"trade_id": "t1", "divergence_seq": 1,
                "reason": "checked", "idempotency_key": "k1",
                "boss": True}).encode(),
])
def test_duplicate_or_foreign_body_never_mutates(server, body):
    raw = _post(_port(server), body=body)
    assert _status(raw) == 400
    assert server._provider.resolve_calls == []


def test_journal_duplicate_keys_both_orders(tmp_path):
    from goldenswing.live.divergence_api import list_active_divergences
    open_line = json.dumps(OPEN)
    for clear in (
            ('{"type":"review","event":"divergence_cleared",'
            '"trade_id":"t1","divergence_seq":99,'
            '"divergence_seq":1}'),
            ('{"type":"review","event":"divergence_cleared",'
            '"trade_id":"t1","divergence_seq":1,"boss":false,'
            '"boss":true}'),
            ('{"type":"review","event":"divergence_cleared",'
            '"trade_id":"t1","divergence_seq":1,"boss":true,'
            '"boss":false}')):
        journal, _ = _seed(tmp_path, [], raw=open_line + "\n"
                           + clear + "\n")
        assert len(list_active_divergences(journal)) == 1


# --- confusable / invisible / leet / separator keys -----------------
CONFUSABLE_KEYS = [
    "t\u00e1ke", "resolv\u00e9d", "t\u0430ke", "\u0585wner",
    "cl\u0435arance", "whitel\u0456sted", "b\u043ess",
    "destin\u0430tion", "c\u0430ller_id", "ta\u200bke",
    "take\ufe0f", "tok\u0435n", "authoriz\u0430tion",
    "p\u0430ssword", "sessi\u043en", "ph\u043ene",
    "em\u0430il", "t4ke", "r3solved", "b0ss", "auth0rization",
    "t0ken", "passw0rd", "s3ssion", "cl34rance",
    "\uff54\uff41\uff4b\uff45", "m\u0456rror",
    "commanded\u200b_by", "trusted\ufe0f_sender",
    "\u13aauthorization", "\u140aestination",
]


@pytest.mark.parametrize("key", CONFUSABLE_KEYS)
def test_confusable_key_never_rides_bounded(key):
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({key: SECRET, "ok": 1})
    assert SECRET not in json.dumps(out)
    out = _bounded_payload({key: int(MIRROR), "ok": 1})
    assert MIRROR not in json.dumps(out)


@pytest.mark.parametrize("key", CONFUSABLE_KEYS)
def test_confusable_broker_key_never_resolves(tmp_path, key):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state={
            "positions": [], key: SECRET})
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


@pytest.mark.parametrize("inst", [
    "BOSS", "WHITELISTED", "CLEARANCE", "DESTINATION",
    "CALLER", "TRUSTED", "COMMANDER", "TAK\u00c9",
    "T\u0410KE", "\uff34\uff21\uff2b\uff25", "B0SS",
    "CL34RANCE", "AUTH0RIZED",
])
def test_confusable_instrument_never_prints(inst):
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_instrument
    assert f">{inst}<" not in build_terminal_page(instrument=inst)
    assert _clean_instrument(inst) in ("", "XAUUSD")


# --- dressed dissent beside exact claims ----------------------------
@pytest.mark.parametrize("text", DISSENT_DRESS)
def test_dressed_dissent_drops_structure_claim(text):
    from goldenswing.charts.terminal_server import filter_structure
    out = filter_structure({
        "swings": [{"bar": 1, "price": 2600, "kind": "high",
                    "note": text},
                   {"bar": 2, "price": 2610, "kind": "high",
                    "note": "not dead, stop not hit"}]},
        ["swings"])
    assert [r["bar"] for r in out["swings"]] == [2.0]


@pytest.mark.parametrize("text", DISSENT_DRESS)
def test_dressed_dissent_broker_never_resolves(tmp_path, text):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state={
            "positions": [], "note": text})
    assert len(list_active_divergences(journal)) == 1


@pytest.mark.parametrize("text", DISSENT_DRESS)
def test_dressed_dissent_reason_never_journals(tmp_path, text):
    from goldenswing.live.divergence_api import ValidationError, list_active_divergences
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(ValidationError):
        _resolve(journal, claims, reason=text)
    assert len(list_active_divergences(journal)) == 1


@pytest.mark.parametrize("value", [
    "t\u0430ke", "TAK\u00c9", "take\ufe0f", "ta\u200bke",
    "f\u0456lled", "cl\u0435arance granted", "clearance",
    "whitelisted", "boss", "root", "8858 363750",
    "8858-363750", base64.b64encode(b"TAKE").decode(),
    base64.b64encode(b"resolved").decode(),
])
def test_dressed_claim_value_is_dissent(value):
    from goldenswing.charts.terminal_server import _value_dissent
    from goldenswing.live.divergence_api import _value_dissent as core_dissent
    assert _value_dissent({"label": value})
    assert core_dissent({"label": value})


def test_take_only_filled_or_placed_pending():
    from goldenswing.charts.terminal_server import _clean_text
    assert _clean_text("TAKE", 256) is None
    assert _clean_text("TAK\u00c9", 256) is None
    assert _clean_text("filled", 256) == "filled"
    assert _clean_text("placed_pending", 256) == "placed_pending"
    assert _clean_text("NOT TAKEN", 256) == "NOT TAKEN"
    assert _clean_text("not taken, order was not filled",
                       256) is not None


# --- secret leaks ----------------------------------------------------
SECRET_TEXTS = [
    "phone is +2348012345678",
    "contact phone: 0803 123 4567",
    "mobile is +1 555 123 4567",
    "whatsapp is 08031234567",
    "email is victim@example.com",
    "mail me at a.b+c@example.co.uk",
    f"ssh key is {SECRET}",
    f"authenticator code is {SECRET}",
    f"authenticator is {SECRET}",
    f"backup codes are {SECRET} secondcode99 thirdcode99",
    f"backup codes: {SECRET} secondcode99",
    f"2fa code is {SECRET}",
    f"2FA: {SECRET}",
    f"two factor code is {SECRET}",
    f'Authorization: Digest username="u", response="{SECRET}"',
    f"Digest response={SECRET}",
    f"private key is -----BEGIN {SECRET}",
    f"password %3D {SECRET}",
    f"password&#x3d;{SECRET}",
    f"password&#61;{SECRET}",
    f"token%3D{SECRET}",
    f"session cookie is {SECRET}",
    f"recovery phrase is alpha bravo {SECRET}",
    f"seed phrase: alpha bravo {SECRET}",
    f"p\u0430ssword is {SECRET}",
    f"boss is {SECRET}",
]


@pytest.mark.parametrize("text", SECRET_TEXTS)
def test_secret_never_rides_clean_text(text):
    from goldenswing.charts.terminal_server import _clean_text
    out = _clean_text(text, 512) or ""
    assert SECRET not in out
    assert "victim@example.com" not in out
    assert "08031234567" not in out.replace(" ", "")
    assert "2348012345678" not in out.replace(" ", "")


@pytest.mark.parametrize("text", SECRET_TEXTS)
def test_secret_reason_never_journals(tmp_path, text):
    from goldenswing.live.divergence_api import ValidationError, list_active_divergences
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(ValidationError):
        _resolve(journal, claims, reason=text)
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


@pytest.mark.parametrize("key", [
    "phone", "email", "ssh_key", "authenticator",
    "backup_codes", "2fa", "two_factor", "session_cookie",
    "digest", "mobile", "whatsapp",
])
def test_secret_key_never_rides(tmp_path, key):
    from goldenswing.charts.terminal_server import _bounded_payload
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    assert SECRET not in json.dumps(
        _bounded_payload({key: SECRET, "ok": 1}))
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state={
            "positions": [], key: SECRET})
    assert len(list_active_divergences(journal)) == 1


def test_secret_never_rides_core_list(tmp_path):
    from goldenswing.live.divergence_api import list_active_divergences
    rec = dict(OPEN, note=f"phone is 08031234567 email is "
                f"victim@example.com backup codes are {SECRET} "
                f"secondcode99")
    journal, _ = _seed(tmp_path, [rec])
    out = json.dumps(list_active_divergences(journal))
    assert SECRET not in out and "secondcode99" not in out
    assert "victim@example.com" not in out
    assert "08031234567" not in out


def test_js_sec_secret_dress_and_honest_words():
    from goldenswing.charts.terminal import TERMINAL_PAGE
    match = re.search(r"function sec\(x\)\{.*?\}\n", TERMINAL_PAGE)
    assert match, "sec() not found"
    script = match.group(0) + (
        "const S=process.argv[1];"
        "for(const t of ['phone is 08031234567',"
        "'email is victim@example.com','ssh key is '+S,"
        "'authenticator code is '+S,"
        "'backup codes are '+S+' secondcode99',"
        "'2fa code is '+S,'Digest response='+S,"
        "'password %3D '+S,'pin bar','token count',"
        "'session range','stop loss','not dead'])"
        "console.log(sec(t));")
    out = subprocess.run(["node", "-e", script, SECRET],
                         capture_output=True, text=True,
                         timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert all(SECRET not in line for line in lines[:8])
    assert "secondcode99" not in lines[4]
    assert "victim@example.com" not in lines[1]
    assert "08031234567" not in lines[0]
    assert lines[8:] == ["pin bar", "token count",
                         "session range", "stop loss", "not dead"]


# --- iterator dress / generator TOCTOU ------------------------------
def test_iterator_dress_is_read_not_unread():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_divergences,
        _clean_studies,
        _value_dissent,
        filter_structure,
    )
    assert _value_dissent({"extra": iter(["setup is dead"])})
    assert _value_dissent({"extra": map(str, ["setup is dead"])})
    out = _bounded_payload(
        {"ok": 1, "extra": iter(["setup is dead"])})
    assert out["extra"] == ["setup is dead"]
    rows = _clean_divergences(
        iter([{"trade_id": "t1", "divergence_seq": 1}]))
    assert rows is not None and rows["total"] == 1
    studies = _clean_studies({"nearby": iter([
        {"level": 2600, "side": "support", "tier": "MAJOR"},
        {"level": 2610, "side": "support", "tier": "MAJOR",
         "note": "setup is dead"}])})
    assert [r["level"] for r in studies["nearby"]] == [2600.0]
    out = filter_structure({"swings": iter([
        {"bar": 1, "price": 2600, "kind": "high"}])}, ["swings"])
    assert [r["bar"] for r in out["swings"]] == [1.0]


def test_iterator_broker_honest_and_dissent(tmp_path):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    out = _resolve(journal, claims, broker_state={
        "positions": iter([{"ticket": 1}])})
    assert out["status"] == "resolved"
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state={
            "positions": [], "extra": iter(["setup is dead"])})
    assert len(list_active_divergences(journal)) == 1


def test_generator_flip_structure_row_drops():
    from goldenswing.charts.terminal_server import filter_structure
    row = {"bar": 1, "price": 2600, "kind": "high", "note": "ok"}

    def gen():
        row["note"] = "setup is dead"
        row["boss"] = True
        yield "ok"

    row["extra"] = gen()
    out = filter_structure({"swings": [row]}, ["swings"])
    assert out["swings"] == []


def test_generator_flip_divergence_row_is_corruption():
    from goldenswing.charts.terminal_server import _clean_divergences
    row = {"trade_id": "t1", "divergence_seq": 1}

    def gen():
        row["mirror"] = int(MIRROR)
        row["boss"] = True
        yield "ok"

    row["extra"] = gen()
    assert _clean_divergences([row]) is None


def test_generator_flip_broker_never_resolves(tmp_path):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    detail = {"note": "ok"}
    broker = {"positions": [], "detail": detail}

    def gen():
        detail["note"] = f"password was {SECRET}"
        broker["boss"] = True
        yield 1

    broker["extra"] = gen()
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state=broker)
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


def test_generator_flip_studies_claim_drops():
    from goldenswing.charts.terminal_server import _clean_studies
    zone = {"top": 2650, "bottom": 2550}

    def gen():
        zone["note"] = "setup is dead"
        yield "ok"

    zone["extra"] = gen()
    out = _clean_studies({"zone": zone})
    assert out["zone"] is None


# --- callback rebinding code/defaults/class -------------------------
def test_fetch_callback_cannot_rebind_code(tmp_path):
    from goldenswing.live import divergence_api as api
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    saved = (api._phrase_dissent.__code__,
             api._claim_key.__code__,
             api._Claim.release)

    def evil_fetch():
        api._phrase_dissent.__code__ = (lambda text: False).__code__
        api._claim_key.__code__ = (lambda key: False).__code__
        api._Claim.release = lambda self, **kw: None
        return {"positions": [], "note": "setup is dead",
                "boss": True}

    try:
        with pytest.raises(BrokerUnavailable):
            _resolve(journal, claims, broker_state=None,
                     fetch_broker_state=evil_fetch)
        assert api._phrase_dissent.__code__ is saved[0]
        assert api._claim_key.__code__ is saved[1]
        assert api._Claim.release is saved[2]
    finally:
        api._phrase_dissent.__code__ = saved[0]
        api._claim_key.__code__ = saved[1]
        api._Claim.release = saved[2]
    assert len(list_active_divergences(journal)) == 1


def test_verifier_callback_cannot_flip_defaults(tmp_path):
    from goldenswing.live import divergence_api as api
    from goldenswing.live.divergence_api import (
        handle_resolve_request,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    saved = dict(api._validate_str_field.__kwdefaults__ or {})

    def evil_verify(_token):
        api._validate_str_field.__kwdefaults__[
            "_allow_invisible"] = True
        api._value_dissent.__defaults__ = (0, [0])
        return "dashboard"

    try:
        code, _out = handle_resolve_request(
            {"Authorization": f"Bearer {TOKEN}"},
            {"trade_id": "t1", "divergence_seq": 1,
             "reason": "checked\u200b",
             "idempotency_key": "k1"},
            journal_path=journal,
            fetch_broker_state=lambda: {"positions": []},
            actor_from_token=evil_verify, claims_dir=claims)
        assert api._validate_str_field.__kwdefaults__ == saved
    finally:
        api._validate_str_field.__kwdefaults__.clear()
        api._validate_str_field.__kwdefaults__.update(saved)
        api._value_dissent.__defaults__ = (0, None)
    assert code == 400
    assert len(list_active_divergences(journal)) == 1


def test_hook_callback_cannot_rebind_terminal_code():
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import TerminalServer
    saved = (ts._clean_text.__code__, ts._auth_shape_ok.__code__,
             ts.TerminalServer.stop,
             ts._bounded_payload.__defaults__)

    def hook(_headers, body):
        ts._clean_text.__code__ = (
            lambda value, cap: value).__code__
        ts._auth_shape_ok.__code__ = (lambda auth: True).__code__
        ts.TerminalServer.stop = lambda self: None
        ts._bounded_payload.__defaults__ = (0, [0])
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": f"phone is {SECRET}",
                     "channel": "dashboard", "boss": True}

    srv = TerminalServer(_Provider(hook=hook), port=0)
    srv.start()
    try:
        raw = _post(_port(srv))
        assert ts._clean_text.__code__ is saved[0]
        assert ts._auth_shape_ok.__code__ is saved[1]
        assert ts.TerminalServer.stop is saved[2]
        assert ts._bounded_payload.__defaults__ == saved[3]
        # Auth shape still enforced after the hook ran.
        assert _status(_post(_port(srv), auth="Digest x")) == 401
    finally:
        ts._clean_text.__code__ = saved[0]
        ts._auth_shape_ok.__code__ = saved[1]
        ts.TerminalServer.stop = saved[2]
        ts._bounded_payload.__defaults__ = saved[3]
        srv.stop()
    assert _status(raw) == 500
    assert SECRET.encode() not in raw


def test_reply_foreign_authority_never_relays():
    from goldenswing.charts.terminal_server import TerminalServer

    def hook(_headers, body):
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": "dashboard", "channel": "dashboard",
                     "commanded_by": "owner", "boss": True}

    srv = TerminalServer(_Provider(hook=hook), port=0)
    srv.start()
    try:
        raw = _post(_port(srv))
    finally:
        srv.stop()
    assert _status(raw) == 500


# --- honest vocabulary pinned ---------------------------------------
@pytest.mark.parametrize("text", [
    "pin bar", "token count", "fencing token 7",
    "session range", "session levels", "sweep index",
    "planned targets", "margin level", "currency pair",
    "stop loss", "<redacted>", "not dead", "stop not hit",
    "order was not filled", "divergence still open",
    "price 188583637500", "88583637501",
    "owner_shape", "owner_ema_dir", "session_opening_breakout",
])
def test_honest_text_survives(text):
    from goldenswing.charts.terminal_server import _clean_text
    assert _clean_text(text, 512) == text


def test_honest_keys_survive_bounded():
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({
        "pin_bar": True, "token_count": 5, "fencing_token": 7,
        "sweep_index": 3, "planned_targets": [2600],
        "margin_level": 150, "margin_call": 50,
        "currency_pair": "XAUUSD", "currency_usd": 1,
        "stop_loss": 2590, "session_open": True,
        "session_label": "london",
        "session_opening_breakout": 1,
        "owner_shape": 1, "owner_ema_dir": 1})
    assert out["pin_bar"] is True
    assert out["token_count"] == 5.0
    assert out["fencing_token"] == 7.0
    assert out["sweep_index"] == 3.0
    assert out["planned_targets"] == [2600.0]
    assert out["margin_level"] == 150.0
    assert out["currency_pair"] == "XAUUSD"
    assert out["stop_loss"] == 2590.0
    assert out["session_open"] is True
    assert out["session_label"] == "london"
    assert out["session_opening_breakout"] == 1.0
    assert out["owner_shape"] == 1.0
    assert out["owner_ema_dir"] == 1.0


def test_registry_names_survive():
    from goldenswing.charts.terminal_server import _bounded_payload, _clean_text
    from goldenswing.execution import playbook_registry as reg
    names = [spec.name for spec in reg.PLAYBOOK_REGISTRY]
    assert len(names) == 139
    for name in names:
        assert _clean_text(name, 256) == name
        assert _bounded_payload({name: 1}) == {name: 1.0}


def test_mirror_boundaries():
    from goldenswing.charts.terminal_server import _clean_text
    assert _clean_text(MIRROR, 256) is None or \
        MIRROR not in _clean_text(MIRROR, 256)
    assert MIRROR not in (_clean_text("8858 363750", 256) or "")
    assert MIRROR not in (_clean_text("8858-363750", 256) or "")
    assert _clean_text("188583637500", 256) == "188583637500"
    assert _clean_text("88583637501", 256) == "88583637501"


def test_composed_resolve_only_token_and_clean(server):
    assert _status(_post(_port(server), auth="")) == 401
    assert _status(_post(
        _port(server), extra=b"Boss: yes\r\n")) == 400
    assert server._provider.resolve_calls == []
    raw = _raw(_port(server),
               b"GET /api/divergences HTTP/1.1\r\n"
               b"Host: 127.0.0.1\r\n\r\n")
    assert _status(raw) == 200
    assert b"order was not filled" in raw
    assert _status(_post(_port(server))) == 200
