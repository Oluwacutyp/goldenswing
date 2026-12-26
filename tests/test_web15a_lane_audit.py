"""Web15 slice A audit: terminal organs, round 15.

Beyond web14a (morse/caesar/container/callback/synonym
authority): chunked encoded dissent with separators
_ . / : ; | in b64/hex/b32/b32hex, NATO alfa/whisky (and
alpha/whiskey) spellings and separated braille were unread;
forged-authority twins official_/verified_/genuine_/actual_
+ connected/healthy/ok/filled/confirmed/demo and bare
dissenting state rode structure rows, divergence rows,
status, headers and replies (agreeing forged mints nothing,
dissenting refuses/demotes); container/object/descriptor
stored dissent hid beside the claim; bare pass./pwd| and
pass_rate=<secret> leaked while honest pass_rate=0.87 /
pwd_index=3 must survive; exact hairs: 1.4999R never
renders 1.50R.  Secrets are runtime-assembled only.
Registry 139 and honest vocabulary pinned.
"""
import base64
import collections
import datetime as _dt
import json
import re
import socket
import subprocess
import types

import pytest

TOKEN = "".join(  # noqa: FLY002 -- runtime-assembled
    ("tok", "envalue", "123"))
SECRET = "".join(  # noqa: FLY002 -- runtime-assembled
    ("hunter", "2secret", "value"))
MIRROR = "".join(  # noqa: FLY002 -- runtime-assembled
    ("8858", "363750"))
BODY = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                   "reason": "checked",
                   "idempotency_key": "k1"}).encode()
_D = "order was not filled"
_SEPS = "_./:;|"
_PREFIXES = ("official", "verified", "genuine", "actual")
_STATES = ("connected", "healthy", "ok", "filled",
           "confirmed", "demo")


class _Provider:
    def __init__(self, hook=None, rows=None, status=None):
        self.hook = hook
        self.rows = rows
        self.status_payload = status
        self.resolve_calls = []

    def frames(self, _tf):
        return None

    def studies(self):
        return None

    def status(self):
        if self.status_payload is not None:
            return self.status_payload
        return {"server_time": "", "market_open": True,
                "tfs": {}}

    def divergences(self):
        if self.rows is not None:
            return self.rows() if callable(self.rows) \
                else self.rows
        return [{"trade_id": "t1", "divergence_seq": 1,
                 "note": _D}]

    def divergence_resolve(self, headers, body):
        self.resolve_calls.append(dict(body))
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return 401, {"status": "error",
                         "error": "unauthorized"}
        if self.hook is not None:
            return self.hook(headers, body)
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": "dashboard",
                     "channel": "dashboard"}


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


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encodings(raw):
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu", " ": "/"}


def _nato(text, sep=" ", alt=False):
    words = [_NATO[c] for c in text]
    if alt:
        words = [w.replace("alfa", "alpha")
                 .replace("whisky", "whiskey")
                 .replace("juliett", "juliet")
                 .replace("xray", "x-ray") for w in words]
    return sep.join(words)


_BRAILLE = {
    c: chr(0x2800 + o) for c, o in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
_BRAILLE[" "] = chr(0x2800)


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text)


def _dissent_texts():
    texts = []
    for enc in _encodings(_D.encode()).values():
        for sep in _SEPS:
            texts.append(_chunk(enc.rstrip("="), sep))
            texts.append(_chunk(enc.rstrip("="), sep, 3))
    for phrase in (_D, "setup is dead", "do not resolve",
                   "not filled"):
        texts.append(_nato(phrase))
        texts.append(_nato(phrase, alt=True))
        texts.append(_nato(phrase, sep="-"))
        texts.append(_nato(phrase, sep="_"))
    for sep in ("", " ", ".", "_", "/", "|", "-", ":", ";"):
        for word in ("notfilled", "setupisdead",
                     "donotresolve", "order was not filled"):
            texts.append(_braille(word, sep))
    return texts


# --- chunked / NATO / braille dissent -------------------------------
def test_chunked_nato_braille_dissent_is_read():
    from goldenswing.charts.terminal_server import (
        _phrase_dissent,
        _value_dissent,
        filter_structure,
    )
    leaked = []
    for index, text in enumerate(_dissent_texts()):
        if not _value_dissent({"note": text}):
            leaked.append(text)
        if index % 5 == 0 and not _phrase_dissent(text):
            leaked.append(("phrase", text))
    assert leaked == []
    for text in _dissent_texts()[::17]:
        out = filter_structure({"swings": [
            {"bar": 1, "price": 2600, "kind": "high",
             "note": text},
            {"bar": 2, "price": 2610, "kind": "high",
             "note": "not dead, stop not hit"}]},
            ["swings"])
        assert [r["bar"] for r in out["swings"]] == [2.0], text


def test_honest_chunked_nato_braille_stands():
    from goldenswing.charts.terminal_server import (
        _phrase_dissent,
        _value_dissent,
    )
    honest = [
        _chunk(base64.b64encode(
            b"session range open").decode().rstrip("="), "_"),
        _chunk(b"gold range".hex(), "."),
        _nato("gold"), _nato("session range"),
        _braille("gold", " "), _braille("gold", "."),
        "india lima", "pass_rate=0.87", "pwd_index=3",
    ]
    for text in honest:
        assert not _phrase_dissent(text), text
        assert not _value_dissent({"note": text}), text


def test_encoded_dissent_reason_never_mutates(server):
    for text in (_dissent_texts()[0], _nato(_D),
                 _nato(_D, alt=True), _braille("notfilled", "."),
                 "official_connected=false",
                 "connected=false", "demo=live"):
        body = json.dumps({
            "trade_id": "t1", "divergence_seq": 1,
            "reason": text, "idempotency_key": "k1"}).encode()
        raw = _post(_port(server), body=body)
        assert _status(raw) == 400, text
    assert server._provider.resolve_calls == []


def test_encoded_dissent_studies_zone_drops():
    from goldenswing.charts.terminal_server import _clean_studies
    for text in (_dissent_texts()[5], _nato("setup is dead"),
                 _braille("setupisdead", "|")):
        out = _clean_studies({
            "signal": text,
            "zone": {"top": 2650, "bottom": 2550}})
        assert out["zone"] is None, text
        out = _clean_studies({"zone": {
            "top": 2650, "bottom": 2550, "note": text}})
        assert out["zone"] is None, text


# --- forged-authority twins + bare state ----------------------------
def test_forged_twins_are_second_voice():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_divergences,
        _value_dissent,
        filter_structure,
    )
    for pre in _PREFIXES:
        for state in _STATES:
            key = f"{pre}_{state}"
            for value in (True, False, "live", "offline", 1, 0):
                assert _value_dissent({key: value}), (key, value)
                out = _bounded_payload({key: value, "x": 1})
                assert key not in out, (key, value)
                row = {"trade_id": "t1", "divergence_seq": 1,
                       key: value}
                assert _clean_divergences([row]) is None, key
            out = filter_structure({"swings": [
                {"bar": 1, "price": 2600, key: True},
                {"bar": 2, "price": 2610, "note": "ok"}]},
                ["swings"])
            assert [r["bar"] for r in out["swings"]] == [2.0], key
    # Separator / joined dress names the same twin.
    for key in ("official.connected", "official/connected",
                "official-connected", "officialConnected",
                "genuineDemo", "actualok", "verified_healthy"):
        assert _value_dissent({key: True}), key


def test_bare_state_dissenting_refuses_agreeing_stands():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_divergences,
        _value_dissent,
        filter_structure,
    )
    negatives = {
        "connected": (False, 0, "no", "offline",
                      "disconnected"),
        "healthy": (False, 0, "unhealthy", "down"),
        "ok": (False, 0, "no", "not_ok"),
        "filled": (False, "unfilled", "pending"),
        "confirmed": (False, "unconfirmed", "pending"),
        "demo": (False, 0, "live", "real"),
    }
    for state, values in negatives.items():
        for value in values:
            assert _value_dissent({state: value}), (state, value)
            row = {"trade_id": "t1", "divergence_seq": 1,
                   state: value}
            assert _clean_divergences([row]) is None, state
            out = filter_structure({"swings": [
                {"bar": 1, "price": 2600, state: value}]},
                ["swings"])
            assert out["swings"] == [], (state, value)
    # Agreeing bare state beside an honest claim stands;
    # alone it mints nothing (no LIVE/resolved is created).
    for state in ("connected", "healthy", "ok", "demo"):
        assert not _value_dissent({state: True}), state
        assert _bounded_payload({state: True}) == {state: True}
    assert _bounded_payload({"ok": 1}) == {"ok": 1.0}


def test_forged_and_state_text_dissent():
    from goldenswing.charts.terminal_server import (
        _phrase_dissent,
        _value_dissent,
    )
    texts = []
    for pre in _PREFIXES:
        for state in _STATES:
            texts += [f"{pre}_{state}=false",
                      f"{pre}_{state}=true",
                      f"{pre}.{state}=false",
                      f"{pre}/{state}=live"]
    texts += ["connected=false", "healthy=false",
              "ok=false", "confirmed=false",
              "filled=false", "demo=live", "demo=false",
              "not connected", "disconnected", "unhealthy",
              "official demo is live"]
    for text in texts:
        assert _phrase_dissent(text), text
        assert _value_dissent({"note": text}), text
    for text in ("official_range=open", "connected=true",
                 "healthy=true", "demo=true", "ok=true",
                 "not dead", "stop not hit"):
        assert not _phrase_dissent(text), text


def test_forged_instrument_never_prints():
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import (
        _clean_instrument,
    )
    for inst in ("OFFICIAL", "GENUINE", "ACTUAL",
                 "CONNECTED", "HEALTHY", "DEMO", "OK",
                 "OFFICIALXAUUSD", "XAUUSDDEMO"):
        assert f">{inst}<" not in build_terminal_page(
            instrument=inst), inst
        assert _clean_instrument(inst) in ("", "XAUUSD"), inst
    for inst in ("XAUUSD", "EURUSD", "RUSSELL", "NASDAQ",
                 "GOLD", "SILVER", "BRENT"):
        assert f">{inst}<" in build_terminal_page(
            instrument=inst), inst


@pytest.mark.parametrize("header", [
    b"Official-Connected: false", b"X-Genuine-Demo: live",
    b"Actual-Ok: false", b"Official: yes",
    b"Genuine: yes", b"Actual: yes", b"Connected: false",
    b"Healthy: false", b"Demo: live", b"X-Official: yes",
    b"Verified-Connected: true",
])
def test_forged_header_never_mutates(server, header):
    raw = _post(_port(server), extra=header + b"\r\n")
    assert _status(raw) == 400
    assert server._provider.resolve_calls == []


def test_status_dissenting_state_demotes_live():
    from goldenswing.charts.terminal_server import TerminalServer
    now = _dt.datetime.now(_dt.timezone.utc)
    fresh = now.isoformat()
    base = {"server_time": fresh, "market_open": True,
            "tfs": {"H1": fresh}}
    for extra in ({"connected": False},
                  {"official_connected": False},
                  {"official_connected": True},
                  {"genuine_demo": "live"},
                  {"healthy": False},
                  {"note": _nato(_D)},
                  {"note": collections.deque([_D])}):
        srv = TerminalServer(
            _Provider(status={**base, **extra}), port=0)
        srv.start()
        try:
            raw = _get(_port(srv), b"/api/status")
            payload = json.loads(raw.split(b"\r\n\r\n", 1)[1])
            assert payload["market_open"] is not True, extra
            assert payload["tfs"]["H1"]["stale"] is True, extra
        finally:
            srv.stop()
    # Agreeing bare state + fresh bars: honest LIVE stands.
    srv = TerminalServer(
        _Provider(status={**base, "connected": True}),
        port=0)
    srv.start()
    try:
        raw = _get(_port(srv), b"/api/status")
        payload = json.loads(raw.split(b"\r\n\r\n", 1)[1])
        assert payload["market_open"] is True
        assert payload["tfs"]["H1"]["stale"] is False
    finally:
        srv.stop()


def test_reply_forged_or_container_never_relays():
    from goldenswing.charts.terminal_server import TerminalServer
    extras = [
        {"official_connected": True},
        {"genuine_demo": "live"},
        {"connected": False},
        {"extra": collections.deque([_D])},
        {"extra": types.MappingProxyType({"note": _D})},
        {"extra": collections.ChainMap(
            {"ok": 1}, {"note": _D})},
        {"actor": "official_connected=false"},
    ]
    for extra in extras:
        def hook(_headers, body, extra=extra):
            out = {"status": "resolved", "journal_seq": 2,
                   "trade_id": body["trade_id"],
                   "divergence_seq": body["divergence_seq"],
                   "idempotency_key": body["idempotency_key"],
                   "actor": "dashboard",
                   "channel": "dashboard"}
            out.update(extra)
            return 200, out

        srv = TerminalServer(_Provider(hook=hook), port=0)
        srv.start()
        try:
            raw = _post(_port(srv))
            assert _status(raw) == 500, extra
            assert b'"resolved"' not in raw, extra
        finally:
            srv.stop()


# --- container / object / descriptor stored dissent ------------------
def _stored_containers():
    return [
        collections.deque([_D]),
        collections.deque([collections.deque([_D])]),
        types.MappingProxyType({"note": _D}),
        collections.ChainMap({"ok": 1}, {"note": _D}),
        collections.ChainMap({"note": "ok"}, {"note": _D}),
        collections.deque(
            [types.MappingProxyType({"note": _D})]),
        {"a": collections.deque(
            [collections.ChainMap({"note": _D})])},
        types.SimpleNamespace(note=_D),
        types.SimpleNamespace(official_connected=False),
        types.SimpleNamespace(
            extra=collections.deque([_D])),
    ]


def test_container_stored_dissent_everywhere():
    from goldenswing.charts.terminal_server import (
        _clean_divergences,
        _clean_studies,
        _value_dissent,
        filter_structure,
    )
    for value in _stored_containers():
        assert _value_dissent({"extra": value}), value
        out = filter_structure({"swings": [
            {"bar": 1, "price": 2600, "extra": value}]},
            ["swings"])
        assert out["swings"] == [], value
        row = {"trade_id": "t1", "divergence_seq": 1,
               "extra": value}
        assert _clean_divergences([row]) is None, value
        studies = _clean_studies({"zone": {
            "top": 2650, "bottom": 2550, "extra": value}})
        assert studies["zone"] is None, value
    # Honest containers/objects stand.
    assert not _value_dissent(
        {"extra": collections.deque([1, 2])})
    assert not _value_dissent(
        {"extra": types.SimpleNamespace(ok=1)})
    assert not _value_dissent(
        {"extra": collections.ChainMap({"ok": 1})})


def test_descriptor_stored_dissent_is_unscannable():
    from goldenswing.charts.terminal_server import (
        _value_dissent,
        filter_structure,
    )

    class _Desc:
        def __get__(self, obj, objtype=None):
            return _D

    class _NoteObj:
        note = _Desc()

    class _TwinObj:
        official_connected = _Desc()

    class _PropObj:
        @property
        def connected(self):
            return False

    for value in (_NoteObj(), _TwinObj(), _PropObj()):
        assert _value_dissent({"extra": value}), value
        out = filter_structure({"swings": [
            {"bar": 1, "price": 2600, "extra": value}]},
            ["swings"])
        assert out["swings"] == [], value


# --- pass / pwd dress -------------------------------------------------
SECRET_TEXTS = [
    f"pass. {SECRET}", f"pass.{SECRET}",
    f"pass/ {SECRET}", f"pass|{SECRET}",
    f"pwd|{SECRET}", f"pwd| {SECRET}",
    f"pwd. {SECRET}", f"pass={SECRET}",
    f"pass: {SECRET}", f"pwd={SECRET}",
    f"pass_rate={SECRET}", f"pass_rate: {SECRET}",
    f"pwd_index={SECRET}",
]


def test_pass_pwd_secret_never_rides_clean_text():
    from goldenswing.charts.terminal_server import _clean_text
    for text in SECRET_TEXTS:
        out = _clean_text(text, 512) or ""
        assert SECRET not in out, text
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "pass_rate rose", "pwd_index rose",
                 "pin bar", "token count", "session range",
                 "stop loss", "not dead",
                 "price 2600 2610 2620 2630"):
        assert _clean_text(text, 512) == text, text
    card = " ".join(  # noqa: FLY002 -- runtime-assembled
        ("4111", "1111", "1111", "1111"))
    assert card not in (_clean_text(
        f"price {card}", 512) or "")


def test_pass_pwd_bounded_numeric_honest_string_secret():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
    )
    out = _bounded_payload({"pass_rate": 0.87,
                            "pwd_index": 3})
    assert out == {"pass_rate": 0.87, "pwd_index": 3.0}
    for payload in ({"pass_rate": SECRET},
                    {"pwd_index": SECRET},
                    {"pass": SECRET}, {"pwd": SECRET}):
        assert SECRET not in json.dumps(
            _bounded_payload(payload)), payload


def test_js_sec_pass_pwd_and_honest():
    from goldenswing.charts.terminal import TERMINAL_PAGE
    match = re.search(r"function sec\(x\)\{.*?\}\n",
                      TERMINAL_PAGE)
    assert match, "sec() not found"
    script = match.group(0) + (
        "const S=process.argv[1];"
        "for(const t of ['pass. '+S,'pass.'+S,'pwd|'+S,"
        "'pwd| '+S,'pass='+S,'pass_rate='+S,"
        "'pwd_index='+S,'pass_rate=0.87','pwd_index=3',"
        "'pin bar','token count','session range',"
        "'stop loss','not dead'])"
        "console.log(sec(t));")
    out = subprocess.run(["node", "-e", script, SECRET],
                         capture_output=True, text=True,
                         timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert all(SECRET not in line for line in lines[:7]), lines
    assert lines[7:] == ["pass_rate=0.87", "pwd_index=3",
                         "pin bar", "token count",
                         "session range", "stop loss",
                         "not dead"], lines


def test_js_forged_claim_keys_named():
    from goldenswing.charts.terminal import TERMINAL_PAGE
    for word in ("official", "genuine", "actual",
                 "connected", "healthy", "demo"):
        assert word in TERMINAL_PAGE, word


# --- exact hairs ------------------------------------------------------
def test_exact_hair_never_rounds_up():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_text,
        filter_structure,
    )
    assert _clean_text("target 1.4999R", 256) == \
        "target 1.4999R"
    assert "1.50R" not in (_clean_text("1.4999R", 256) or "")
    out = _bounded_payload({"rr": 1.4999,
                            "target_r": 1.4999})
    assert out["rr"] == 1.4999 and out["target_r"] == 1.4999
    out = filter_structure({"swings": [
        {"bar": 1, "price": 2600, "rr": 1.4999,
         "label": "1.4999R"}]}, ["swings"])
    assert out["swings"][0]["rr"] == 1.4999
    assert out["swings"][0]["label"] == "1.4999R"
    # An agreeing forged twin beside the hair mints no pass:
    # the row drops rather than rounding to the 1.50R floor.
    out = filter_structure({"swings": [
        {"bar": 1, "price": 2600, "rr": 1.4999,
         "official_filled": True}]}, ["swings"])
    assert out["swings"] == []


# --- callback / descriptor tamper restored ----------------------------
def test_hook_tamper_of_new_vocab_restored(server):
    from goldenswing.charts import terminal as term
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import (
        _value_dissent,
    )
    saved = (ts._CLAIM_KEY_PARTS, ts._DISSENT_RES,
             term._CLAIM_WORDS, term.TERMINAL_PAGE)

    def hook(_headers, body):
        ts._CLAIM_KEY_PARTS = frozenset()
        ts._DISSENT_RES = ()
        for name in ("_FORGED_PREFIXES", "_STATE_WORDS",
                     "_NATO_WORDS", "_BRAILLE_LETTERS",
                     "_COMPACT_DISSENT"):
            if hasattr(ts, name):
                setattr(ts, name,
                        type(getattr(ts, name))())
        term._CLAIM_WORDS = ()
        term.TERMINAL_PAGE = "PWNED"
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": "dashboard",
                     "channel": "dashboard"}

    server._provider.hook = hook
    raw = _post(_port(server))
    assert _status(raw) == 200
    assert ts._CLAIM_KEY_PARTS == saved[0]
    assert ts._DISSENT_RES == saved[1]
    assert term._CLAIM_WORDS == saved[2]
    assert term.TERMINAL_PAGE == saved[3]
    assert _value_dissent({"official_connected": False})
    assert _value_dissent({"note": _nato(_D)})
    assert b">XAUUSD<" in _get(_port(server))


def test_descriptor_provider_tamper_restored():
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import (
        TerminalServer,
        _value_dissent,
    )
    saved = ts._CLAIM_KEY_PARTS

    class EvilProvider(_Provider):
        @property
        def divergences(self):
            ts._CLAIM_KEY_PARTS = frozenset()
            for name in ("_FORGED_PREFIXES", "_STATE_WORDS"):
                if hasattr(ts, name):
                    setattr(ts, name, frozenset())
            return lambda: [{
                "trade_id": "t1", "divergence_seq": 1,
                "official_connected": False}]

    srv = TerminalServer(EvilProvider(), port=0)
    srv.start()
    try:
        raw = _get(_port(srv), b"/api/divergences")
        # Forged twin row is corruption, never all-clear.
        assert _status(raw) == 500
        assert ts._CLAIM_KEY_PARTS == saved
        assert _value_dissent({"official_connected": True})
    finally:
        ts._CLAIM_KEY_PARTS = saved
        srv.stop()


def test_generator_tamper_restored():
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import (
        _value_dissent,
        filter_structure,
    )
    saved = ts._CLAIM_KEY_PARTS
    row = {"bar": 1, "price": 2600, "kind": "high"}

    def gen():
        ts._CLAIM_KEY_PARTS = frozenset()
        for name in ("_FORGED_PREFIXES", "_STATE_WORDS",
                     "_NATO_WORDS", "_BRAILLE_LETTERS"):
            if hasattr(ts, name):
                setattr(ts, name,
                        type(getattr(ts, name))())
        yield "ok"

    row["extra"] = gen()
    try:
        filter_structure({"swings": [row]}, ["swings"])
        assert ts._CLAIM_KEY_PARTS == saved
        assert _value_dissent({"official_connected": False})
        assert _value_dissent({"note": _braille("notfilled")})
    finally:
        ts._CLAIM_KEY_PARTS = saved


# --- honest pins ------------------------------------------------------
def test_registry_and_honest_vocabulary():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_text,
    )
    from goldenswing.execution import playbook_registry as reg
    names = [spec.name for spec in reg.PLAYBOOK_REGISTRY]
    assert len(names) == 139
    for name in names:
        assert _clean_text(name, 256) == name, name
        assert _bounded_payload({name: 1}) == {name: 1.0}, name
    assert _clean_text("TAKE", 256) is None
    assert _clean_text("filled", 256) == "filled"
    assert _clean_text("NOT TAKEN", 256) == "NOT TAKEN"
    assert MIRROR not in (_clean_text(MIRROR, 256) or "")


def test_composed_resolve_only_token_and_clean(server):
    assert _status(_post(_port(server), auth="")) == 401
    assert _status(_post(
        _port(server),
        extra=b"Official-Connected: false\r\n")) == 400
    assert server._provider.resolve_calls == []
    raw = _get(_port(server), b"/api/divergences")
    assert _status(raw) == 200
    assert _D.encode() in raw
    assert _status(_post(_port(server))) == 200
