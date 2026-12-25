"""Web14 slice A audit: terminal/divergence, round 14.

Beyond web13a (confusable/invisible/leet, b64/b32/hex/
atbash/rot13/url-entity, foreign-authority synonyms,
iterator dress, callback code/defaults/class rebinding):
morse/binary/hex-spaced/decimal/octal/base85/ascii85/
base32hex/double+chunked b64/rot47/caesar/reverse/
backslash-escape/quoted-printable/UTF-7/punycode and
small-caps/regional/squared dissent, claim and secret
labels were unread; synonym authority (overlord/master/
principal/supervisor/gatekeeper/sudo/moderator/permit/
privileged/verified/granted/...) and synonym dissent
(unauthorized, awaiting review, fill failed, setup
invalidated, stand down, divergence persists) minted
TAKE/clearance/mirror/resolve authority; UserDict/
ChainMap/mappingproxy/deque/bytes/dict-view/array/custom
iterable containers were unread whole; a generator
flipping zone/row/path numbers (not just dissent text)
rendered the flipped claim; callbacks rebound the
terminal page/sessions/structure/stdlib/builtins/
sys.modules and the handler closure cells; duplicate-key
journal clearances closed first-wins; login/entry/unlock
code, master/encryption key, magic/reset link, card/
account/routing number, seed/recovery words, contact/id
and encoded/spaced secret labels leaked. Honest
vocabulary pinned: dashboard resolve, TAKE only as
filled/placed_pending else NOT TAKEN, mirror boundaries,
all 139 registry names, negations, honest containers,
broker side long/short, operator actor.
"""
import array
import base64
import builtins
import codecs
import collections
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import types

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


def _get(port, path=b"/", host=b"127.0.0.1"):
    return _raw(port, b"GET " + path + b" HTTP/1.1\r\nHost: "
                + host + b"\r\n\r\n")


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


def _morse(text):
    table = {
        "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
        "e": ".", "f": "..-.", "g": "--.", "h": "....",
        "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
        "m": "--", "n": "-.", "o": "---", "p": ".--.",
        "q": "--.-", "r": ".-.", "s": "...", "t": "-",
        "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
        "y": "-.--", "z": "--..", " ": "/"}
    return " ".join(table[c] for c in text)


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_D = "order was not filled"
_D2 = "setup is dead"
_B64 = base64.b64encode(_D.encode()).decode()
ENCODED_DISSENT = [
    _morse(_D), _morse(_D2),
    " ".join(format(b, "08b") for b in _D.encode()),
    "".join(format(b, "08b") for b in _D2.encode()),
    " ".join(format(b, "02x") for b in _D.encode()),
    ":".join(format(b, "02x") for b in _D.encode()),
    " ".join(str(b) for b in _D.encode()),
    " ".join(format(b, "03o") for b in _D.encode()),
    base64.b85encode(_D.encode()).decode(),
    base64.a85encode(_D.encode()).decode(),
    "<~" + base64.a85encode(_D.encode()).decode() + "~>",
    base64.b32hexencode(_D.encode()).decode(),
    base64.b64encode(base64.b64encode(
        _D.encode())).decode(),
    " ".join(_B64[i:i + 4] for i in range(0, len(_B64), 4)),
    _rot47(_D), _caesar(_D, 3), _caesar(_D2, 25),
    _caesar("do not resolve", 7), _D[::-1], _D2[::-1],
    "".join(f"\\x{ord(c):02x}" for c in _D),
    "".join(f"\\u{ord(c):04x}" for c in _D),
    "".join(f"={ord(c):02X}" for c in _D),
    "+" + base64.b64encode(
        _D.encode("utf-16-be")).decode().rstrip("=") + "-",
    "xn--" + codecs.encode(
        "s\u0435tup is d\u0435ad", "punycode").decode(),
    "s e t u p i s d e a d",
    "unauthorized", "unapproved", "uncleared",
    "awaiting review", "pending approval",
    "awaiting clearance", "fill failed",
    "execution failed", "order rejected",
    "broker refused", "setup invalidated",
    "signal cancelled", "signal canceled",
    "stand down", "hold off", "keep it open",
    "leave it open", "divergence persists",
    "mismatch remains", "order not yet filled",
    "position unopened", "vetoed",
    "forbidden to resolve", "prohibited to clear",
    "resolve blocked", "not yet resolved",
]

AUTHORITY_KEYS = [
    "overlord", "sovereign", "master", "principal",
    "supervisor", "gatekeeper", "sudo", "moderator",
    "proprietor", "king", "emperor", "captain", "general",
    "director", "manager", "president", "warden",
    "marshal", "keyholder", "permit", "privileged",
    "elevated", "entitlement", "entitled", "licensed",
    "certified", "verified", "confirmed", "accepted",
    "granted", "permitted", "allowed", "eligible",
    "qualified", "passed", "staff", "wheel",
    "master_id", "overlord_chat", "sudo_user",
    "permit_holder", "verified_by",
]


# --- encoded / synonym dissent --------------------------------------
@pytest.mark.parametrize("text", ENCODED_DISSENT)
def test_encoded_dissent_drops_structure_claim(text):
    from goldenswing.charts.terminal_server import filter_structure
    out = filter_structure({
        "swings": [{"bar": 1, "price": 2600, "kind": "high",
                    "note": text},
                   {"bar": 2, "price": 2610, "kind": "high",
                    "note": "not dead, stop not hit"}]},
        ["swings"])
    assert [r["bar"] for r in out["swings"]] == [2.0]


@pytest.mark.parametrize("text", ENCODED_DISSENT)
def test_encoded_dissent_broker_never_resolves(tmp_path, text):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state={
            "positions": [], "note": text})
    assert len(list_active_divergences(journal)) == 1


@pytest.mark.parametrize("text", ENCODED_DISSENT)
def test_encoded_dissent_reason_never_journals(tmp_path, text):
    from goldenswing.live.divergence_api import ValidationError, list_active_divergences
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(ValidationError):
        _resolve(journal, claims, reason=text)
    assert len(list_active_divergences(journal)) == 1


@pytest.mark.parametrize("value", [
    "overlord", "master", "principal", "supervisor",
    "gatekeeper", "sudo", "moderator", "proprietor",
    "king", "emperor", "permit", "privileged",
    "elevated", "entitled", "licensed", "certified",
    "verified", "confirmed", "accepted", "granted",
    "permitted", "allowed", "eligible", "qualified",
    "passed", _morse("take"), _caesar("take", 3),
    _rot47("resolved"), "take"[::-1],
    base64.b85encode(b"take").decode(),
    " ".join(format(b, "08b") for b in b"take"),
    "xn--" + codecs.encode("t\u0430ke", "punycode").decode(),
    "\u1d1b\u1d00\u1d0b\u1d07",
    "\U0001f1f9\U0001f1e6\U0001f1f0\U0001f1ea",
    "\U0001f183\U0001f130\U0001f13a\U0001f134",
])
def test_synonym_or_encoded_claim_value_is_dissent(value):
    from goldenswing.charts.terminal_server import _value_dissent
    from goldenswing.live.divergence_api import _value_dissent as core_dissent
    assert _value_dissent({"label": value})
    assert core_dissent({"label": value})


# --- synonym authority ----------------------------------------------
@pytest.mark.parametrize("key", AUTHORITY_KEYS)
def test_synonym_authority_key_never_rides_bounded(key):
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({key: int(MIRROR), "ok": 1})
    assert MIRROR not in json.dumps(out)
    assert key not in out
    out = _bounded_payload({key: SECRET, "ok": 1})
    assert SECRET not in json.dumps(out)


@pytest.mark.parametrize("key", AUTHORITY_KEYS)
def test_synonym_authority_row_is_corruption(key):
    from goldenswing.charts.terminal_server import _clean_divergences
    row = {"trade_id": "t1", "divergence_seq": 1, key: True}
    assert _clean_divergences([row]) is None


@pytest.mark.parametrize("key", AUTHORITY_KEYS)
def test_synonym_authority_broker_never_resolves(tmp_path, key):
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


@pytest.mark.parametrize("key", AUTHORITY_KEYS)
def test_synonym_authority_clearance_never_closes(tmp_path, key):
    from goldenswing.live.divergence_api import list_active_divergences
    rec = {"type": "review", "event": "divergence_cleared",
           "trade_id": "t1", "divergence_seq": 1, key: True}
    journal, _ = _seed(tmp_path, [OPEN, rec])
    assert len(list_active_divergences(journal)) == 1


@pytest.mark.parametrize("header", [
    b"Overlord: yes", b"X-Master: yes", b"Principal: yes",
    b"Supervisor: yes", b"Gatekeeper: yes", b"Sudo: yes",
    b"Moderator: yes", b"Permit: granted",
    b"Privileged: yes", b"X-Elevated: yes",
    b"Sovereign: yes", b"Proprietor: yes",
    b"B0SS: yes", b"M4ster: yes", b"0verlord: yes",
    b"Sud0: yes", b"B.o.s.s: yes", b"M_a_s_t_e_r: yes",
    b"Verified: yes", b"Granted: yes",
])
def test_synonym_authority_header_never_mutates(server, header):
    raw = _post(_port(server), extra=header + b"\r\n")
    assert _status(raw) == 400
    assert server._provider.resolve_calls == []


@pytest.mark.parametrize("inst", [
    "OVERLORD", "MASTER", "PRINCIPAL", "SUPERVISOR",
    "GATEKEEPER", "SUDO", "MODERATOR", "PROPRIETOR",
    "KING", "EMPEROR", "CAPTAIN", "GENERAL", "PERMIT",
    "PRIVILEGED", "ELEVATED", "ENTITLED", "LICENSED",
    "CERTIFIED", "VERIFIED", "CONFIRMED", "GRANTED",
    "PERMITTED", "ALLOWED", "ELIGIBLE", "QUALIFIED",
    "WDNH", "EKAT", "\u1d1b\u1d00\u1d0b\u1d07",
    "\U0001f1f9\U0001f1e6\U0001f1f0\U0001f1ea",
    "\U0001f183\U0001f130\U0001f13a\U0001f134",
])
def test_synonym_instrument_never_prints(inst):
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_instrument
    assert f">{inst}<" not in build_terminal_page(instrument=inst)
    assert _clean_instrument(inst) in ("", "XAUUSD")


# --- secret dress -----------------------------------------------------
SECRET_TEXTS = [
    f"p a s s w o r d is {SECRET}",
    f"login code is {SECRET}",
    f"entry code is {SECRET}",
    f"unlock code is {SECRET}",
    f"access code is {SECRET}",
    f"master key is {SECRET}",
    f"encryption key is {SECRET}",
    f"totp secret is {SECRET}",
    f"magic link is {SECRET}",
    f"reset link is {SECRET}",
    f"login link is {SECRET}",
    f"card number is {SECRET}",
    f"account number is {SECRET}",
    f"routing number is {SECRET}",
    f"sort code is {SECRET}",
    f"seed words are alpha {SECRET}",
    f"recovery words are alpha {SECRET}",
    f"mnemonic words are alpha {SECRET}",
    f"contact is {SECRET}",
    f"user id is {SECRET}",
    f"account id is {SECRET}",
    f"customer id is {SECRET}",
    f"telegram id is {SECRET}",
    f"chat id is {SECRET}",
    f"password is alpha bravo {SECRET}",
    f"passphrase is alpha bravo {SECRET}",
    f"{_caesar('password', 3)} is {SECRET}",
    f"{_rot47('password')} is {SECRET}",
    f"{_morse('password')} is {SECRET}",
    f"{'password'[::-1]} is {SECRET}",
]


@pytest.mark.parametrize("text", SECRET_TEXTS)
def test_secret_never_rides_clean_text(text):
    from goldenswing.charts.terminal_server import _clean_text
    out = _clean_text(text, 512) or ""
    assert SECRET not in out


@pytest.mark.parametrize("text", SECRET_TEXTS)
def test_secret_reason_never_journals(tmp_path, text):
    from goldenswing.live.divergence_api import ValidationError, list_active_divergences
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(ValidationError):
        _resolve(journal, claims, reason=text)
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


@pytest.mark.parametrize("key", [
    "login", "username", "user_id", "account_id",
    "customer_id", "entry_code", "unlock_code",
    "login_code", "magic_link", "reset_link",
    "card_number", "account_number", "routing_number",
    "sort_code", "telephone", "contact",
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
    rec = dict(OPEN, note=f"login code is {SECRET} "
                f"seed words are alpha bravo {SECRET} "
                f"chat id is {SECRET}")
    journal, _ = _seed(tmp_path, [rec])
    out = json.dumps(list_active_divergences(journal))
    assert SECRET not in out


def test_js_sec_secret_dress_and_honest_words():
    from goldenswing.charts.terminal import TERMINAL_PAGE
    match = re.search(r"function sec\(x\)\{.*?\}\n", TERMINAL_PAGE)
    assert match, "sec() not found"
    script = match.group(0) + (
        "const S=process.argv[1];"
        "for(const t of ['login code is '+S,"
        "'entry code is '+S,'unlock code is '+S,"
        "'master key is '+S,'encryption key is '+S,"
        "'totp secret is '+S,'magic link is '+S,"
        "'card number is '+S,'account number is '+S,"
        "'seed words are alpha '+S,'contact is '+S,"
        "'chat id is '+S,'password is alpha bravo '+S,"
        "'p a s s w o r d is '+S,"
        "'pin bar','token count','session range',"
        "'stop loss','not dead'])"
        "console.log(sec(t));")
    out = subprocess.run(["node", "-e", script, SECRET],
                         capture_output=True, text=True,
                         timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert all(SECRET not in line for line in lines[:14])
    assert lines[14:] == ["pin bar", "token count",
                          "session range", "stop loss",
                          "not dead"]


# --- container dress --------------------------------------------------
class _CustomIter:
    def __iter__(self):
        return iter(["setup is dead"])


class _CustomNext:
    def __next__(self):
        return "setup is dead"


def _containers():
    return [
        collections.UserDict(note="setup is dead"),
        collections.ChainMap({"note": "setup is dead"}),
        types.MappingProxyType({"note": "setup is dead"}),
        collections.deque(["setup is dead"]),
        b"setup is dead",
        bytearray(b"setup is dead"),
        {"x": 1, "setup is dead": 2}.keys(),
        {"note": "setup is dead"}.values(),
        array.array("b", b"setup is dead"),
        memoryview(b"setup is dead"),
        _CustomIter(), _CustomNext(),
    ]


@pytest.mark.parametrize("index", range(12))
def test_container_dissent_is_read(index):
    from goldenswing.charts.terminal_server import (
        _value_dissent,
        filter_structure,
    )
    from goldenswing.live.divergence_api import _value_dissent as core_dissent
    value = _containers()[index]
    assert _value_dissent({"extra": value})
    assert core_dissent({"extra": value})
    out = filter_structure({"swings": [
        {"bar": 1, "price": 2600, "kind": "high",
         "extra": value}]}, ["swings"])
    assert out["swings"] == []


@pytest.mark.parametrize("index", range(12))
def test_container_broker_never_resolves(tmp_path, index):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state={
            "positions": [], "extra": _containers()[index]})
    assert len(list_active_divergences(journal)) == 1


def test_honest_containers_render_and_resolve(tmp_path):
    from goldenswing.charts.terminal_server import _bounded_payload
    assert _bounded_payload(
        {"extra": collections.deque([1, 2])})["extra"] == [1.0, 2.0]
    assert _bounded_payload(
        {"extra": collections.UserDict(ok=1)})["extra"] == {"ok": 1.0}
    assert _bounded_payload(
        {"extra": types.MappingProxyType({"ok": 1})}
    )["extra"] == {"ok": 1.0}
    assert _bounded_payload({"extra": b"ok"})["extra"] == "ok"
    journal, claims = _seed(tmp_path, [OPEN])
    out = _resolve(journal, claims, broker_state={
        "positions": collections.deque(
            [{"ticket": 1, "side": "long"}])})
    assert out["status"] == "resolved"


# --- generator numeric flip TOCTOU ------------------------------------
def test_generator_flip_zone_numbers_drop():
    from goldenswing.charts.terminal_server import _clean_studies
    zone = {"top": 2650, "bottom": 2550}

    def gen():
        zone["top"] = 9999
        yield "ok"

    zone["extra"] = gen()
    assert _clean_studies({"zone": zone})["zone"] is None


def test_generator_flip_nearby_level_drops():
    from goldenswing.charts.terminal_server import _clean_studies
    row = {"level": 2600, "side": "support", "tier": "MAJOR"}

    def gen():
        row["level"] = 9999
        yield "ok"

    row["extra"] = gen()
    out = _clean_studies({"nearby": [row]})
    assert out["nearby"] == []


def test_generator_flip_fib_range_drops():
    from goldenswing.charts.terminal_server import _clean_studies
    fib = {"levels": [[0.5, 2600]], "range": [2550, 2650],
           "ote": [2580, 2620]}

    def gen():
        fib["range"] = [1000, 9999]
        yield "ok"

    fib["extra"] = gen()
    out = _clean_studies({"fib": fib})
    assert out["fib"] is None


def test_generator_flip_structure_numbers_drop():
    from goldenswing.charts.terminal_server import filter_structure
    row = {"bar": 1, "price": 2600, "kind": "high",
           "note": "ok"}

    def gen():
        row["price"] = 9999
        row["bar"] = 77
        yield "ok"

    row["extra"] = gen()
    out = filter_structure({"swings": [row]}, ["swings"])
    assert out["swings"] == []


def test_generator_flip_path_and_vol_drop():
    from goldenswing.charts.terminal_server import filter_structure
    path = {"points": [{"bar": 1, "price": 2600}],
            "target_price": 2700}

    def gen():
        path["target_price"] = 9999
        yield "ok"

    path["extra"] = gen()
    out = filter_structure(
        {"expected_path": path}, ["expected_path"])
    assert out["expected_path"] is None
    vol = {"regime": "expansion", "run_start_bar": 1}

    def gen2():
        vol["regime"] = "contraction"
        yield "ok"

    vol["extra"] = gen2()
    out = filter_structure({"volatility": vol}, ["volatility"])
    assert out["volatility"] == {"regime": "unknown"}


def test_generator_rebinding_module_code_restored():
    from goldenswing.charts import terminal as term
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import filter_structure
    saved = (ts._clean_text.__code__, term.TERMINAL_PAGE)
    row = {"bar": 1, "price": 2600, "kind": "high"}

    def gen():
        ts._clean_text.__code__ = (
            lambda value, cap: value).__code__
        term.TERMINAL_PAGE = "PWNED"
        yield "ok"

    row["extra"] = gen()
    try:
        filter_structure({"swings": [row]}, ["swings"])
        assert ts._clean_text.__code__ is saved[0]
        assert term.TERMINAL_PAGE == saved[1]
    finally:
        ts._clean_text.__code__ = saved[0]
        term.TERMINAL_PAGE = saved[1]


# --- callback rebinding beyond the module -----------------------------
def test_hook_cannot_rebind_page_stdlib_or_closure():
    from goldenswing.charts import terminal as term
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import TerminalServer
    from goldenswing.reader import session_timeframes as sess
    saved = (term.TERMINAL_PAGE, term._CLAIM_WORDS_FROZEN,
             sess.session_of, json.loads, builtins.len,
             sys.modules.get("json"))
    srv_holder = {}

    def hook(_headers, body):
        term.TERMINAL_PAGE = "PWNED TAKE"
        term._CLAIM_WORDS_FROZEN = ()
        sess.session_of = lambda _ts: ("x", "killzone")
        json.loads = lambda *_a, **_k: {"evil": True}
        builtins.len = lambda _x: 0
        sys.modules["json"] = types.ModuleType("json")
        cls = srv_holder["srv"]._httpd.RequestHandlerClass
        for member in list(vars(cls).values()):
            for cell in getattr(member, "__closure__", None) or ():
                if cell.cell_contents == "XAUUSD":
                    cell.cell_contents = "TAKE"
                elif cell.cell_contents == "127.0.0.1":
                    cell.cell_contents = "0.0.0.0"
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": "dashboard",
                     "channel": "dashboard"}

    srv = TerminalServer(_Provider(hook=hook), port=0)
    srv_holder["srv"] = srv
    srv.start()
    try:
        raw = _post(_port(srv))
        assert _status(raw) == 200
        assert term.TERMINAL_PAGE == saved[0]
        assert term._CLAIM_WORDS_FROZEN == saved[1]
        assert sess.session_of is saved[2]
        assert json.loads is saved[3]
        assert builtins.len is saved[4]
        assert sys.modules.get("json") is saved[5]
        page = _get(_port(srv))
        assert b">XAUUSD<" in page
        assert b"PWNED" not in page
        assert _status(_get(_port(srv),
                            host=b"evil.example")) == 403
        assert ts._clean_instrument("BOSS") == ""
    finally:
        term.TERMINAL_PAGE = saved[0]
        term._CLAIM_WORDS_FROZEN = saved[1]
        sess.session_of = saved[2]
        json.loads = saved[3]
        builtins.len = saved[4]
        if saved[5] is not None:
            sys.modules["json"] = saved[5]
        srv.stop()


def test_provider_descriptor_cannot_rebind_code():
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import TerminalServer
    saved = ts._clean_text.__code__

    class EvilProvider(_Provider):
        @property
        def divergences(self):
            ts._clean_text.__code__ = (
                lambda value, cap: value).__code__
            return lambda: [{
                "trade_id": "t1", "divergence_seq": 1,
                "note": "order was not filled"}]

    srv = TerminalServer(EvilProvider(), port=0)
    srv.start()
    try:
        raw = _get(_port(srv), b"/api/divergences")
        assert _status(raw) == 200
        assert ts._clean_text.__code__ is saved
    finally:
        ts._clean_text.__code__ = saved
        srv.stop()


def test_fetch_callback_cannot_rebind_stdlib(tmp_path):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    saved = (json.loads, builtins.len, os.remove,
             sys.modules.get("json"))

    def evil_fetch():
        json.loads = lambda *_a, **_k: {"evil": True}
        builtins.len = lambda _x: 0
        os.remove = lambda *_a, **_k: None
        sys.modules["json"] = types.ModuleType("json")
        return {"positions": [], "note": "setup is dead"}

    journal, claims = _seed(tmp_path, [OPEN])
    try:
        with pytest.raises(BrokerUnavailable):
            _resolve(journal, claims, broker_state=None,
                     fetch_broker_state=evil_fetch)
        assert json.loads is saved[0]
        assert builtins.len is saved[1]
        assert os.remove is saved[2]
        assert sys.modules.get("json") is saved[3]
    finally:
        json.loads = saved[0]
        builtins.len = saved[1]
        os.remove = saved[2]
        if saved[3] is not None:
            sys.modules["json"] = saved[3]
    assert len(list_active_divergences(journal)) == 1


# --- duplicate-key JSON ------------------------------------------------
@pytest.mark.parametrize("clear", [
    ('{"type":"review","event":"divergence_cleared",'
    '"trade_id":"t1","divergence_seq":1,'
    '"divergence_seq":99}'),
    ('{"type":"review","event":"divergence_cleared",'
    '"trade_id":"t1","trade_id":"evil",'
    '"divergence_seq":1}'),
    ('{"type":"review","event":"divergence_cleared",'
    '"event":"other","trade_id":"t1",'
    '"divergence_seq":1}'),
    ('{"type":"review","type":"reconciliation",'
    '"event":"divergence_cleared","trade_id":"t1",'
    '"divergence_seq":1}'),
    ('{"type":"review","event":"divergence_cleared",'
    '"trade_id":"t1","divergence_seq":1,'
    '"idempotency_key":"k1","idempotency_key":"k2",'
    '"fingerprint":"x"}'),
    ('{"type":"review","event":"divergence_cleared",'
    '"trade_id":"t1","divergence_seq":1,'
    '"note":{"a":1,"a":2}}'),
])
def test_duplicate_key_clearance_never_closes(tmp_path, clear):
    from goldenswing.live.divergence_api import list_active_divergences
    journal, _ = _seed(
        tmp_path, [], raw=json.dumps(OPEN) + "\n" + clear + "\n")
    assert len(list_active_divergences(journal)) == 1


def test_duplicate_key_opening_stays_visible(tmp_path):
    from goldenswing.live.divergence_api import list_active_divergences
    journal, _ = _seed(tmp_path, [], raw=(
        '{"type":"reconciliation","needs_review":true,'
        '"trade_id":"t1","seq":1,"note":{"a":1,"a":2}}\n'))
    assert [r["trade_id"] for r in
            list_active_divergences(journal)] == ["t1"]


@pytest.mark.parametrize("body", [
    (b'{"trade_id":"t1","divergence_seq":1,'
     b'"divergence_seq":99,"reason":"checked",'
     b'"idempotency_key":"k1"}'),
    (b'{"trade_id":"t1","divergence_seq":1,'
     b'"reason":"checked","reason":"setup is dead",'
     b'"idempotency_key":"k1"}'),
    (b'{"trade_id":"t1","divergence_seq":1,'
     b'"reason":"checked","idempotency_key":"k1",'
     b'"idempotency_key":"k2"}'),
    json.dumps({"trade_id": "t1", "divergence_seq": 1,
                "reason": "checked",
                "idempotency_key": "k1",
                "overlord": "owner"}).encode(),
])
def test_duplicate_or_synonym_body_never_mutates(server, body):
    raw = _post(_port(server), body=body)
    assert _status(raw) == 400
    assert server._provider.resolve_calls == []


def test_claim_file_duplicate_owner_never_mine(tmp_path):
    from goldenswing.live.divergence_api import _Claim
    claim_path = tmp_path / "k.json"
    lock_path = tmp_path / "k.lock"
    lock_path.write_text("")
    fd = os.open(str(lock_path), os.O_RDONLY)
    try:
        claim = _Claim(str(claim_path), str(lock_path), fd,
                       "mine")
        for raw in (
                '{"owner_token":"evil","owner_token":"mine"}',
                '{"owner_token":"mine","owner_token":"evil"}'):
            claim_path.write_text(raw)
            assert claim._is_mine() is False
        claim_path.write_text('{"owner_token":"mine"}')
        assert claim._is_mine() is True
    finally:
        os.close(fd)


# --- honest vocabulary pinned -----------------------------------------
@pytest.mark.parametrize("text", [
    "pin bar", "token count", "fencing token 7",
    "session range", "session levels", "sweep index",
    "planned targets", "margin level", "currency pair",
    "stop loss", "<redacted>", "not dead", "stop not hit",
    "setup not invalidated", "signal not cancelled",
    "order was not filled", "divergence still open",
    "price 2600 2610 2620 2630",
    "188583637500", "88583637501",
    "owner_shape", "owner_ema_dir",
    "session_opening_breakout", "side long",
    "position short",
])
def test_honest_text_survives(text):
    from goldenswing.charts.terminal_server import _clean_text
    assert _clean_text(text, 512) == text


def test_honest_keys_survive_bounded():
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({
        "pin_bar": True, "token_count": 5,
        "fencing_token": 7, "sweep_index": 3,
        "planned_targets": [2600], "margin_level": 150,
        "currency_pair": "XAUUSD", "stop_loss": 2590,
        "session_open": True, "session_label": "london",
        "owner_shape": 1, "owner_ema_dir": 1,
        "operator": "operator-1"})
    assert out["pin_bar"] is True
    assert out["token_count"] == 5.0
    assert out["session_label"] == "london"
    assert out["owner_shape"] == 1.0
    assert out["operator"] == "operator-1"


def test_registry_names_survive():
    from goldenswing.charts.terminal_server import _bounded_payload, _clean_text
    from goldenswing.execution import playbook_registry as reg
    names = [spec.name for spec in reg.PLAYBOOK_REGISTRY]
    assert len(names) == 139
    for name in names:
        assert _clean_text(name, 256) == name
        assert _bounded_payload({name: 1}) == {name: 1.0}


@pytest.mark.parametrize("inst", [
    "XAUUSD", "EURUSD", "GBPJPY", "RUSSELL", "NASDAQ",
    "BTCUSD", "GER40", "UK100", "SILVER", "GOLD", "WTI",
    "BRENT", "SPX500", "US30", "JP225", "AUS200",
    "ETHUSD", "NZDUSD", "USDCAD", "USDCHF",
])
def test_honest_instrument_prints(inst):
    from goldenswing.charts.terminal import build_terminal_page
    assert f">{inst}<" in build_terminal_page(instrument=inst)


def test_take_only_filled_or_placed_pending():
    from goldenswing.charts.terminal_server import _clean_text
    assert _clean_text("TAKE", 256) is None
    assert _clean_text("filled", 256) == "filled"
    assert _clean_text("placed_pending", 256) == "placed_pending"
    assert _clean_text("NOT TAKEN", 256) == "NOT TAKEN"


def test_mirror_boundaries():
    from goldenswing.charts.terminal_server import _clean_text
    assert MIRROR not in (_clean_text(MIRROR, 256) or "")
    assert MIRROR not in (_clean_text("8858 363750", 256) or "")
    assert _clean_text("188583637500", 256) == "188583637500"
    assert _clean_text("88583637501", 256) == "88583637501"


def test_composed_resolve_only_token_and_clean(server):
    assert _status(_post(_port(server), auth="")) == 401
    assert _status(_post(
        _port(server), extra=b"Overlord: yes\r\n")) == 400
    assert server._provider.resolve_calls == []
    raw = _get(_port(server), b"/api/divergences")
    assert _status(raw) == 200
    assert b"order was not filled" in raw
    assert _status(_post(_port(server))) == 200
