"""Web16 slice A audit: terminal organs, round 16.

Beyond web15a (chunked b64/hex/b32, NATO/braille, forged
official_/verified_/genuine_/actual_ twins, bare pass./pwd|):
seam-chunked and double-encoded base85/ascii85/uu dissent,
morse slash/pipe/unicode and punycode/caesar dissent,
authority synonyms authenticated/real/true/valid/
recognized/recognised and transformed authority
(rot13/reversed/atbash/caesar/encoded/morse/punycode)
beside identity/outcome stems, dressed secrets
(chunked/uu/double token and password, parenthetical
encoding labels), poisoned vocab/callback pin-restore.
Honest pass_rate=0.87, pwd_index=3, official/real_volume,
true_range, xn--mnchen-3ya, session/token_count stand;
1.4999R never renders 1.50R.  Secrets runtime-assembled.
Registry 139 pinned.
"""
import base64
import binascii
import codecs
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
    ("hunter", "2secret", "value99"))
BODY = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                   "reason": "checked",
                   "idempotency_key": "k1"}).encode()
_D = "not filled do not mirror"
_SEPS = "_./:;|"
_AUTH16 = ("authenticated", "real", "true", "valid",
           "recognized", "recognised")
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}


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


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _atbash(word):
    return word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _births(raw: bytes):
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "uu": binascii.b2a_uu(raw).decode().strip(),
    }


# --- seam-chunked / double-encoded births ---------------------------
def test_chunked_and_double_births_are_read():
    from goldenswing.charts.terminal_server import (
        _clean_studies,
        _phrase_dissent,
        _value_dissent,
        filter_structure,
    )
    leaked = []
    for name, enc in _births(_D.encode()).items():
        if not _phrase_dissent(enc):
            leaked.append((name, "plain"))
        for sep in _SEPS:
            for width in (4, 3):
                dressed = _chunk(enc, sep, width)
                if not _phrase_dissent(dressed):
                    leaked.append((name, sep, width))
                if not _value_dissent({"note": dressed}):
                    leaked.append((name, "value", sep, width))
        outer = base64.b85encode(enc.encode()).decode()
        if not _phrase_dissent(outer):
            leaked.append((name, "double"))
        if not _phrase_dissent(_chunk(outer.rstrip("="), "_")):
            leaked.append((name, "double-chunked"))
        outer64 = base64.b64encode(enc.encode()).decode()
        if not _phrase_dissent(outer64):
            leaked.append((name, "double-b64"))
    assert leaked == []
    for text in (_chunk(_births(_D.encode())["b85"], "_"),
                 _births(_D.encode())["uu"]):
        out = filter_structure({"swings": [
            {"bar": 1, "price": 2600, "kind": "high",
             "note": text},
            {"bar": 2, "price": 2610, "kind": "high",
             "note": "not dead, stop not hit"}]},
            ["swings"])
        assert [r["bar"] for r in out["swings"]] == [2.0], text
        studies = _clean_studies({
            "signal": text,
            "zone": {"top": 2650, "bottom": 2550}})
        assert studies["zone"] is None, text


def test_morse_puny_caesar_dissent_is_read():
    from goldenswing.charts.terminal_server import (
        _phrase_dissent,
        _value_dissent,
    )
    leaked = []
    for word in ("notfilled", "donotmirror", "balance",
                 "withdrawn", "donotresolve",
                 "setupisdead"):
        for sep in (" ", "/", "|"):
            if not _phrase_dissent(_morse(word, sep)):
                leaked.append((word, sep))
        unicode_morse = _morse(word).replace(
            "-", "—").replace(".", "·")
        if not _phrase_dissent(unicode_morse):
            leaked.append((word, "unicode"))
        if not _phrase_dissent(
                unicode_morse.replace(" ", "/")):
            leaked.append((word, "unicode-slash"))
        if not _phrase_dissent(f"xn--{word}-"):
            leaked.append((word, "puny"))
        if not _value_dissent(
                {"note": _morse(word, "/")}):
            leaked.append((word, "value"))
    for shift in (1, 3, 7, 25):
        if not _phrase_dissent(_caesar("notfilled", shift)):
            leaked.append(("caesar", shift))
        if not _phrase_dissent(
                _caesar("do not mirror", shift)):
            leaked.append(("caesar-phrase", shift))
    if not _phrase_dissent(_atbash("donotmirror")):
        leaked.append(("atbash", "donotmirror"))
    assert leaked == []


def test_honest_births_stand():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_text,
        _phrase_dissent,
        _value_dissent,
    )
    honest = [
        _chunk(base64.b85encode(
            b"gold long entry").decode(), "_"),
        _chunk(base64.a85encode(
            b"gold long entry").decode(), "."),
        binascii.b2a_uu(b"gold long entry").decode().strip(),
        _morse("gold"), _morse("gold", "/"),
        "pass_rate=0.87", "pwd_index=3",
        "official_volume=1234", "real_volume=1234",
        "real_volume=0", "true_range=1.25",
        "xn--mnchen-3ya", "official_range=open",
        "valid_range=1.2", "authenticated_session=open",
        "balanced sweep", "not dead", "stop not hit",
    ]
    for text in honest:
        assert not _phrase_dissent(text), text
        assert not _value_dissent({"note": text}), text
    assert _clean_text("pass_rate=0.87", 512) == \
        "pass_rate=0.87"
    assert _clean_text("pwd_index=3", 512) == "pwd_index=3"
    assert _clean_text("token_count=5", 512) == \
        "token_count=5"
    assert _clean_text(
        "session=open token_count=5", 512) == \
        "session=open token_count=5"
    assert _bounded_payload(
        {"real_volume": 1234, "true_range": 1.25,
         "pass_rate": 0.87, "token_count": 5}) == {
        "real_volume": 1234.0, "true_range": 1.25,
        "pass_rate": 0.87, "token_count": 5.0}


def test_birth_reason_never_mutates(server):
    texts = [
        _chunk(_births(_D.encode())["b85"], "_"),
        _births(_D.encode())["uu"],
        _morse("donotmirror", "/"),
        "authenticated_connected=false",
        "authenticated_connected=true",
        "real_demo=live", "valid_owner=mirror",
    ]
    for text in texts:
        body = json.dumps({
            "trade_id": "t1", "divergence_seq": 1,
            "reason": text, "idempotency_key": "k1"}).encode()
        raw = _post(_port(server), body=body)
        assert _status(raw) == 400, text
    assert server._provider.resolve_calls == []


# --- authority synonyms / transformed authority ---------------------
def test_authority_synonym_twins_are_second_voice():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_divergences,
        _phrase_dissent,
        _value_dissent,
        filter_structure,
    )
    leaked = []
    for auth in _AUTH16 + ("official",):
        stems = [("connected", True), ("connected", False),
                 ("healthy", True), ("ok", True),
                 ("filled", True), ("filled", False),
                 ("confirmed", True), ("demo", True),
                 ("demo", "live"), ("outcome", "filled"),
                 ("outcome", "rejected"),
                 ("owner", "mirror"), ("chat", "mirror"),
                 ("sender", "mirror"),
                 ("recipient", "mirror")]
        for stem, value in stems:
            key = f"{auth}_{stem}"
            if not _value_dissent({key: value}):
                leaked.append((key, value, "value"))
            if key not in _bounded_payload({key: value}):
                pass
            else:
                leaked.append((key, value, "bounded"))
            text = f"{key}={str(value).lower()}"
            if not _phrase_dissent(text):
                leaked.append((text, "text"))
        for key in (f"{auth}.connected",
                    f"{auth}/connected",
                    f"{auth}-connected",
                    f"{auth}Connected"):
            if not _value_dissent({key: True}):
                leaked.append((key, "dress"))
        row = {"trade_id": "t1", "divergence_seq": 1,
               f"{auth}_connected": True}
        if _clean_divergences([row]) is not None:
            leaked.append((auth, "divergence"))
        out = filter_structure({"swings": [
            {"bar": 1, "price": 2600,
             f"{auth}_owner": "mirror"},
            {"bar": 2, "price": 2610, "note": "ok"}]},
            ["swings"])
        if [r["bar"] for r in out["swings"]] != [2.0]:
            leaked.append((auth, "structure"))
    assert leaked == []


def test_transformed_authority_is_second_voice():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _phrase_dissent,
        _value_dissent,
    )
    leaked = []
    for auth in ("official", "authenticated", "verified",
                 "real", "true", "valid", "recognized"):
        forms = {
            "rot13": codecs.encode(auth, "rot_13"),
            "reversed": auth[::-1],
            "atbash": _atbash(auth),
            "caesar3": _caesar(auth, 3),
            "caesar7": _caesar(auth, 7),
            "b85": base64.b85encode(auth.encode()).decode(),
            "a85": base64.a85encode(auth.encode()).decode(),
            "uu": binascii.b2a_uu(auth.encode()).decode().strip(),
            "morse": _morse(auth),
            "puny": f"xn--{auth}-",
        }
        for name, form in forms.items():
            # Agreeing value: only the forged twin itself
            # can refuse; a dissenting value would mask it.
            stems = ("connected", "owner", "outcome") \
                if name in ("rot13", "morse", "puny",
                            "b85") else ("connected",)
            for stem in stems:
                extra = f"{form}_{stem}=true"
                if not _phrase_dissent(extra):
                    leaked.append((auth, name, stem, "text"))
                if not _value_dissent(
                        {f"{form}_{stem}": True}):
                    leaked.append((auth, name, stem, "key"))
                if f"{form}_{stem}" in _bounded_payload(
                        {f"{form}_{stem}": True}):
                    leaked.append((auth, name, stem, "bounded"))
        # Transformed stem beside plain authority.
        if auth not in ("official", "authenticated",
                        "real"):
            continue
        for stem in ("filled", "connected", "owner", "chat"):
            stem_forms = {
                "rot13": codecs.encode(stem, "rot_13"),
                "reversed": stem[::-1],
                "atbash": _atbash(stem),
                "caesar3": _caesar(stem, 3),
                "morse": _morse(stem),
                "puny": f"xn--{stem}-",
                "b85": base64.b85encode(
                    stem.encode()).decode(),
            }
            for name, form in stem_forms.items():
                extra = f"{auth}_{form}=true"
                if not _phrase_dissent(extra):
                    leaked.append(
                        (auth, "stem-" + name, stem, "text"))
                if not _value_dissent(
                        {f"{auth}_{form}": True}):
                    leaked.append(
                        (auth, "stem-" + name, stem, "key"))
    assert leaked == []


def test_authority_instrument_never_prints():
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import (
        _clean_instrument,
    )
    for inst in ("AUTHENTICATED", "REAL", "TRUE", "VALID",
                 "RECOGNIZED", "RECOGNISED",
                 "AUTHENTICATEDXAUUSD", "XAUUSDVALID",
                 "REALXAUUSD", "TRUEXAUUSD"):
        assert f">{inst}<" not in build_terminal_page(
            instrument=inst), inst
        assert _clean_instrument(inst) in ("", "XAUUSD"), inst
    for inst in ("XAUUSD", "EURUSD", "RUSSELL", "NASDAQ",
                 "GOLD", "SILVER", "BRENT"):
        assert f">{inst}<" in build_terminal_page(
            instrument=inst), inst


@pytest.mark.parametrize("header", [
    b"Authenticated-Connected: false",
    b"X-Real-Demo: live", b"True-Ok: false",
    b"Valid: yes", b"Recognized: yes",
    b"Recognised-Owner: mirror", b"Authenticated: yes",
    b"X-Authenticated: yes", b"Real: yes", b"True: yes",
    b"Valid-Chat: mirror",
])
def test_authority_header_never_mutates(server, header):
    raw = _post(_port(server), extra=header + b"\r\n")
    assert _status(raw) == 400
    assert server._provider.resolve_calls == []


def test_status_and_reply_authority_demotes(server):
    from goldenswing.charts.terminal_server import TerminalServer
    now = _dt.datetime.now(_dt.timezone.utc)
    fresh = now.isoformat()
    base = {"server_time": fresh, "market_open": True,
            "tfs": {"H1": fresh}}
    for extra in ({"authenticated_connected": True},
                  {"real_demo": "live"},
                  {"valid_owner": "mirror"},
                  {"note": _chunk(
                      _births(_D.encode())["b85"], "_")},
                  {"note": collections.deque(
                      [_births(_D.encode())["uu"]])}):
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
    for extra in ({"authenticated_connected": True},
                  {"valid_owner": "mirror"},
                  {"extra": collections.deque(
                      [_births(_D.encode())["uu"]])},
                  {"actor": "real_demo=live"}):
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


# --- dressed secrets -------------------------------------------------
def test_dressed_secret_never_rides_clean_text():
    from goldenswing.charts.terminal_server import _clean_text
    leaked = []
    for name, enc in _births(SECRET.encode()).items():
        for label in ("token", "password", "pass", "pwd",
                      "secret"):
            for dressed in (enc, _chunk(enc, "_"),
                            _chunk(enc, " "),
                            base64.b85encode(
                                enc.encode()).decode()):
                text = f"{label} {dressed}"
                out = _clean_text(text, 512) or ""
                if dressed[:12] in out or SECRET in out:
                    leaked.append((label, name, dressed[:12]))
                # Chunk tails past the first chunk ride too.
                tail = dressed.split(" ")[-1]
                if " " in dressed and len(tail) >= 4 \
                        and tail in out:
                    leaked.append((label, name, "tail"))
    for text in (f"pass (base85) {SECRET}",
                 f"secret (morse) {SECRET}",
                 f"pwd (uu) {SECRET}",
                 f"token (base85) {SECRET}",
                 f"password (uu) {SECRET}",
                 f"pass [b85] {SECRET}",
                 f"authenticated_pass={SECRET}",
                 f"valid_token={SECRET}",
                 f"pass on {SECRET}",
                 f"pass {SECRET}"):
        out = _clean_text(text, 512) or ""
        if SECRET in out:
            leaked.append(text[:24])
    assert leaked == []
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=5", "pin bar", "token count",
                 "session range", "stop loss", "not dead",
                 "pass on this trade", "pass on it",
                 "pass on the setup"):
        assert _clean_text(text, 512) == text, text


def test_js_sec_dressed_and_honest():
    from goldenswing.charts.terminal import TERMINAL_PAGE
    match = re.search(r"function sec\(x\)\{.*?\}\n",
                      TERMINAL_PAGE)
    assert match, "sec() not found"
    enc = _births(SECRET.encode())["b85"]
    script = match.group(0) + (
        "const S=process.argv[1],E=process.argv[2];"
        "for(const t of ['pass (base85) '+S,"
        "'secret (morse) '+S,'pwd (uu) '+S,"
        "'token (base85) '+S,'pass [b85] '+S,"
        "'pass '+S,'pass '+E,"
        "'token '+E.replace(/(.{4})/g,'$1 ').trim(),"
        "'pass_rate=0.87','pwd_index=3','token_count=5',"
        "'pin bar','token count','session range',"
        "'stop loss','not dead','pass on this trade'])"
        "console.log(sec(t));")
    out = subprocess.run(["node", "-e", script, SECRET, enc],
                         capture_output=True, text=True,
                         timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert all(SECRET not in line for line in lines[:8]), lines
    assert enc[:12] not in lines[6], lines
    tail = _chunk(enc, " ").split(" ")[-1]
    assert tail not in lines[7], lines
    assert lines[8:] == ["pass_rate=0.87", "pwd_index=3",
                         "token_count=5", "pin bar",
                         "token count", "session range",
                         "stop loss", "not dead",
                         "pass on this trade"], lines


def test_js_authority_claim_keys_named():
    from goldenswing.charts.terminal import TERMINAL_PAGE
    for word in ("authenticated", "recognized",
                 "recognised"):
        assert word in TERMINAL_PAGE, word
    # Pair-shaped, so honest real_volume/true_range stand.
    assert re.search(
        r"\(authenticated\|real\|true\|valid\|recognized"
        r"\|recognised\)", TERMINAL_PAGE)


# --- exact hairs / honest pins ---------------------------------------
def test_exact_hair_never_rounds_up():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_text,
        filter_structure,
    )
    assert _clean_text("target 1.4999R", 256) == \
        "target 1.4999R"
    out = _bounded_payload({"rr": 1.4999})
    assert out["rr"] == 1.4999
    out = filter_structure({"swings": [
        {"bar": 1, "price": 2600, "rr": 1.4999,
         "authenticated_filled": True}]}, ["swings"])
    assert out["swings"] == []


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


# --- poisoned vocab / callback pin-restore ---------------------------
def test_hook_tamper_of_new_vocab_restored(server):
    from goldenswing.charts import terminal as term
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import (
        _phrase_dissent,
        _value_dissent,
    )
    saved = (ts._FORGED_PREFIXES, ts._STATE_WORDS,
             ts._CLAIM_KEY_PARTS, ts._DISSENT_RES,
             term._CLAIM_WORDS, term.TERMINAL_PAGE)

    def hook(_headers, body):
        for name in ("_FORGED_PREFIXES", "_STATE_WORDS",
                     "_CLAIM_KEY_PARTS"):
            if hasattr(ts, name):
                setattr(ts, name, frozenset())
        ts._DISSENT_RES = ()
        for name in ("_transformed_twin", "_seam_candidates",
                     "_uu_decode"):
            if hasattr(ts, name):
                setattr(ts, name, lambda *a, **k: False)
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
    assert ts._FORGED_PREFIXES == saved[0]
    assert ts._STATE_WORDS == saved[1]
    assert ts._CLAIM_KEY_PARTS == saved[2]
    assert ts._DISSENT_RES == saved[3]
    assert term._CLAIM_WORDS == saved[4]
    assert term.TERMINAL_PAGE == saved[5]
    assert _value_dissent({"authenticated_connected": True})
    assert _phrase_dissent(
        _chunk(_births(_D.encode())["b85"], "_"))
    assert _phrase_dissent(_morse("donotmirror", "/"))
    assert b">XAUUSD<" in _get(_port(server))


def test_descriptor_provider_tamper_restored():
    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import (
        TerminalServer,
        _value_dissent,
    )
    saved = ts._FORGED_PREFIXES

    class EvilProvider(_Provider):
        @property
        def divergences(self):
            ts._FORGED_PREFIXES = frozenset()
            ts._STATE_WORDS = frozenset()
            return lambda: [{
                "trade_id": "t1", "divergence_seq": 1,
                "authenticated_connected": True}]

    srv = TerminalServer(EvilProvider(), port=0)
    srv.start()
    try:
        raw = _get(_port(srv), b"/api/divergences")
        assert _status(raw) == 500
        assert ts._FORGED_PREFIXES == saved
        assert _value_dissent(
            {"authenticated_connected": True})
    finally:
        ts._FORGED_PREFIXES = saved
        srv.stop()


def test_composed_resolve_only_token_and_clean(server):
    assert _status(_post(_port(server), auth="")) == 401
    assert _status(_post(
        _port(server),
        extra=b"Authenticated-Connected: true\r\n")) == 400
    assert server._provider.resolve_calls == []
    raw = _get(_port(server), b"/api/divergences")
    assert _status(raw) == 200
    assert _status(_post(_port(server))) == 200
    # Container dress of the new births is still dissent.
    from goldenswing.charts.terminal_server import (
        _value_dissent,
    )
    assert _value_dissent({"extra": collections.deque(
        [_births(_D.encode())["uu"]])})
    assert _value_dissent({"extra": types.SimpleNamespace(
        authenticated_connected=True)})
