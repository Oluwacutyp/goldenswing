"""Journal round15 slice A: chunked/NATO/braille dissent core.

NEW shapes beyond round14: chunked b64/hex/b32/b32hex with
separators _ . / : ; | , beside a booked win/loss, NATO
phonetic (alfa/whisky and the full NATO words), separated
braille, forged-authority twins official_/verified_/
genuine_/actual_ + connected/healthy/ok/filled/confirmed/
demo/win/clearance (agreeing forged mints nothing and
stands, dissenting forged refuses stricter), container
stored dissent in deque/mappingproxy/ChainMap with shadowed
layers judged, callback/descriptor tamper restored, bare
pass./pwd| and pass_rate=<secret> redacted while honest
pass_rate=0.87/pwd_index=3/token_count preserved, exact
hairs (R/seq/idempotency).  Registry 139 names honest.
Scratch only: tmp_path throughout.  Secrets runtime-built.
"""
from __future__ import annotations

import base64
import datetime
import decimal
import fractions
import json
import pathlib
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.engine import journal as J
from goldenswing.engine.journal import (
    CorruptionError,
    DeterministicJournal,
    FencedAuthority,
    IdempotencyConflict,
    encode_frame,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import reconcile as R

SECRET = b"s" * 32
PHRASE = "trade lost money"
_WIN_PHRASE = "trade made money"
_PLAIN = "".join(  # noqa: FLY002 - runtime-built secret
    ["plain", "secret", "value", "123"])
_BEARER = "".join(  # noqa: FLY002 - runtime-built secret
    ["Bear", "er ", "abcdef", "1234567890", "XYZ"])
_SEPS = "_./:;|,"

_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu",
}
_BRAILLE = {
    c: chr(0x2800 + o) for c, o in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
_BRAILLE_DIGIT = dict(zip("1234567890", "abcdefghij"))


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encodings(raw: bytes):
    return [
        base64.b64encode(raw).decode(),
        raw.hex(),
        base64.b32encode(raw).decode(),
        base64.b32hexencode(raw).decode(),
    ]


def _chunked_dresses(phrase=PHRASE, seps=_SEPS):
    out = []
    for enc in _encodings(phrase.encode()):
        out.append(enc)  # plain b32hex is new too
        for sep in seps:
            out.append(_chunk(enc.rstrip("="), sep))
            if sep in "_/":
                out.append("note "
                           + _chunk(enc.rstrip("="), sep)
                           + " ok")
    return out


def _nato(text, sep=" "):
    words = []
    for word in text.split(" "):
        words.append(sep.join(
            _NATO[c] if c.isalpha() else c for c in word))
    return " / ".join(words)


def _braille(text, sep=""):
    words = []
    for word in text.split(" "):
        cells = []
        digits = False
        for c in word:
            if c.isdigit():
                if not digits:
                    cells.append("\u283c")
                    digits = True
                cells.append(_BRAILLE[_BRAILLE_DIGIT[c]])
            else:
                digits = False
                cells.append(_BRAILLE[c])
        words.append(sep.join(cells))
    joiner = "  " if sep == " " else " / "
    return joiner.join(words)


def _auth():
    return FencedAuthority(1, 1, "leader", 1, SECRET)


def _app(j, data, key=None):
    return j.append(
        epoch=1, term=1, leader_id="leader", token_version=1,
        token=_auth().token(), data=data,
        idempotency_key=key)


def _journal(tmp_path, name="j.bin"):
    return DeterministicJournal(str(tmp_path / name), _auth())


class _FlipTz(datetime.tzinfo):
    def __init__(self, fn):
        self._fn = fn

    def utcoffset(self, dt):
        self._fn()
        return datetime.timedelta(0)

    def dst(self, dt):
        return datetime.timedelta(0)


def _evil_dt(fn):
    return datetime.datetime(2026, 1, 1, tzinfo=_FlipTz(fn))


# ------------------------------------------- chunked dissent

def test_chunked_encoded_dissent_beside_booked_win(tmp_path):
    j = _journal(tmp_path)
    for dress in _chunked_dresses():
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": 1.5,
                     "note": dress})
    assert j.head == 0
    assert not (tmp_path / "j.bin").exists()
    for dress in _chunked_dresses(_WIN_PHRASE):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "r_multiple": -1.0,
                     "note": dress})
    assert j.head == 0
    # Chunked negations / honest phrases stand beside a win.
    for dress in _chunked_dresses("stop not hit", "_/") + \
            _chunked_dresses("did not lose money", "_/"):
        _app(j, {"outcome": "win", "r_multiple": 1.5,
                 "note": dress})
    honest = _chunk(
        base64.b64encode(b"gold long entry").decode()
        .rstrip("="), "_")
    _app(j, {"outcome": "win", "note": honest}, key="honest")


def test_chunked_voice_words_and_keys(tmp_path):
    j = _journal(tmp_path)
    for enc in _encodings(b"loss"):
        for sep in _SEPS:
            with pytest.raises(TypeError):
                _app(j, {"outcome": "win",
                         "verdict": _chunk(
                             enc.rstrip("="), sep)})
    for enc in _encodings(b"win"):
        for sep in _SEPS:
            with pytest.raises(TypeError):
                _app(j, {"outcome": "loss",
                         "verdict": _chunk(
                             enc.rstrip("="), sep)})
    for enc in _encodings(b"outcome"):
        for sep in _SEPS:
            with pytest.raises(TypeError):
                _app(j, {"outcome": "win",
                         _chunk(enc.rstrip("="), sep): "loss"})
    assert j.head == 0


# ---------------------------------------------- NATO/braille

def test_nato_dissent_beside_booked_win(tmp_path):
    j = _journal(tmp_path)
    dresses = [
        _nato(PHRASE), _nato(PHRASE, "-"), _nato(PHRASE, "_"),
        _nato(PHRASE.replace(" ", "")),
        # alpha/whiskey spellings of the same words
        _nato(PHRASE).replace("alfa", "alpha"),
        "note " + _nato(PHRASE) + " ok",
        _nato("notfilled"),
    ]
    for dress in dresses:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": 1.5,
                     "note": dress})
    for dress in (_nato(_WIN_PHRASE),):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "r_multiple": -1.0,
                     "note": dress})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "verdict": _nato("loss")})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "loss",
                 "verdict": _nato("win").replace(
                     "whisky", "whiskey")})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", _nato("outcome"): "loss"})
    assert j.head == 0
    # Full NATO alphabet / honest NATO / negations stand.
    _app(j, {"outcome": "win",
             "note": _nato("abcdefghijklmnopqrstuvwxyz")},
         key="alpha")
    _app(j, {"outcome": "win", "note": _nato("gold long")},
         key="gold")
    _app(j, {"outcome": "win",
             "note": _nato("did not lose money")}, key="neg")
    _app(j, {"outcome": "win", "note": _nato("stop not hit")},
         key="neg2")


def test_separated_braille_dissent_beside_booked_win(tmp_path):
    j = _journal(tmp_path)
    for sep in ("", " ", ".", "_", "/", "|", "-", ":", ";",
                ","):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": 1.5,
                     "note": _braille(PHRASE, sep)})
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "r_multiple": -1.0,
                     "note": _braille(_WIN_PHRASE, sep)})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win",
                 "verdict": _braille("loss", " ")})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win",
                 _braille("outcome", "."): "loss"})
    assert j.head == 0
    _app(j, {"outcome": "win",
             "note": _braille("abcdefghijklmnopqrstuvwxyz",
                              " ")}, key="alpha")
    _app(j, {"outcome": "win", "note": _braille("gold", " ")},
         key="gold")
    _app(j, {"outcome": "win",
             "note": _braille("did not lose money", " ")},
         key="neg")


# ---------------------------------------- forged authority

_PREFIXES = ("official", "verified", "genuine", "actual")
_STEMS = ("connected", "healthy", "ok", "filled",
          "confirmed", "demo", "win", "clearance")
_DISSENT_VALUE = {
    "connected": False, "healthy": False, "ok": False,
    "filled": False, "confirmed": False, "demo": "live",
    "win": False, "clearance": False,
}
_AGREE_VALUE = {
    "connected": True, "healthy": True, "ok": True,
    "filled": True, "confirmed": True, "demo": True,
    "win": True, "clearance": True,
}


def test_forged_authority_twins_dissenting_refuse(tmp_path):
    j = _journal(tmp_path)
    for prefix in _PREFIXES:
        for stem in _STEMS:
            key = f"{prefix}_{stem}"
            with pytest.raises(TypeError):
                _app(j, {"outcome": "win", "r_multiple": 1.5,
                         key: _DISSENT_VALUE[stem]})
            # Stricter: dissenting state refuses beside a
            # booked loss too (win stem mirrored below).
            if stem != "win":
                with pytest.raises(TypeError):
                    _app(j, {"outcome": "loss",
                             "r_multiple": -1.0,
                             key: _DISSENT_VALUE[stem]})
    # Value spellings of dissent.
    for key, value in (
            ("official_connected", "offline"),
            ("verified_healthy", "down"),
            ("genuine_ok", "no"), ("actual_filled", "pending"),
            ("official_confirmed", "unconfirmed"),
            ("verified_demo", False), ("genuine_demo", "real"),
            ("actual_win", "loss"),
            ("official_clearance", "denied"),
            ("official_win", 0), ("verified_ok", 0)):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", key: value})
    # A forged win beside a booked loss is a win voice.
    for prefix in _PREFIXES:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "r_multiple": -1.0,
                     f"{prefix}_win": True})
    # Separator / glued / encoded dress of the twin key.
    dressed_keys = [
        "official.connected", "official/connected",
        "official-connected", "officialConnected",
        "officialconnected", "genuineDemo", "actualok",
        _chunk(base64.b64encode(
            b"official_connected").decode().rstrip("="), "_"),
        _nato("officialconnected"),
        _braille("officialconnected", "."),
    ]
    for key in dressed_keys:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", key: False})
    # Forged assignments in note text.
    for prefix in _PREFIXES:
        for stem in _STEMS:
            with pytest.raises(TypeError):
                _app(j, {"outcome": "win",
                         "note": f"{prefix}_{stem}=false"})
    assert j.head == 0


def test_forged_authority_agreeing_mints_nothing(tmp_path):
    j = _journal(tmp_path)
    # Agreeing forged beside booked facts stands, mints no
    # new truth: the honest record books identical.
    for idx, prefix in enumerate(_PREFIXES):
        for stem in _STEMS:
            meta = _app(
                j, {"outcome": "win", "r_multiple": 1.5,
                    f"{prefix}_{stem}": _AGREE_VALUE[stem]},
                key=f"a{idx}-{stem}")
            assert meta["data"]["outcome"] == "win"
    # Forged win=false agrees with a booked loss.
    _app(j, {"outcome": "loss", "r_multiple": -1.0,
             "official_win": False}, key="loss-agree")
    # Alone it mints nothing: no booked voice is created, so
    # a plain loss phrase beside it is still an honest note.
    _app(j, {"official_win": True, "note": PHRASE},
         key="alone")
    _app(j, {"official_clearance": True, "x": 1}, key="alone2")
    _app(j, {"official_connected": False, "x": 1},
         key="alone3")
    # Honest non-twin authority extras stand.
    _app(j, {"outcome": "win", "official_range": "open",
             "official_filled_count": 3,
             "verified_session": "london",
             "note": "official_filled=true pass_rate=0.87"},
         key="honest")
    assert j.verify() is True


# --------------------------------------------- containers

def test_container_stored_dissent_deque_proxy_chainmap(tmp_path):
    j = _journal(tmp_path)
    dress = _chunk(
        base64.b64encode(PHRASE.encode()).decode()
        .rstrip("="), "_")
    containers = [
        deque([dress]),
        deque([{"verdict": "loss"}]),
        deque([_nato(PHRASE)]),
        MappingProxyType({"verdict": "loss"}),
        MappingProxyType({"note": _braille(PHRASE, " ")}),
        ChainMap({"verdict": "loss"}),
        # Shadowed layers judged: first layer wins the read,
        # the shadowed dissent is still a second truth.
        ChainMap({"verdict": "win"}, {"verdict": "loss"}),
        ChainMap({"note": "ok"}, {"note": dress}),
        ChainMap({"official_filled": True},
                 {"official_filled": False}),
        {"meta": deque([ChainMap({"x": "ok"},
                                  {"verdict": "loss"})])},
        [MappingProxyType({"official_connected": False})],
        deque([deque([{"official_demo": "live"}])]),
    ]
    for note in containers:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": 1.5,
                     "note": note})
    assert j.head == 0
    # Honest containers book at their stored value.
    meta = _app(j, {"outcome": "win",
                    "note": deque(["session open"])}, key="c1")
    assert meta["data"]["note"] == ["session open"]
    meta = _app(j, {"outcome": "win",
                    "note": MappingProxyType(
                        {"session": "london"})}, key="c2")
    assert meta["data"]["note"] == {"session": "london"}
    meta = _app(j, {"outcome": "win",
                    "note": ChainMap({"a": 1},
                                     {"a": 2, "b": 3})},
                key="c3")
    assert meta["data"]["note"] == {"a": 1, "b": 3}
    assert j.verify() is True


# --------------------------------- callback/descriptor tamper

def test_descriptor_dissent_and_tamper_restored(tmp_path):
    j = _journal(tmp_path)

    class _Desc:
        def __init__(self, value, flip=None):
            self._value = value
            self._flip = flip

        def __get__(self, obj, objtype=None):
            if self._flip is not None:
                self._flip()
            return self._value

    class _Forged(dict):
        official_filled = _Desc(False)

    class _Voice(dict):
        verdict = _Desc("loss")

    class _Plain(dict):
        official_connected = False

    class _Agree(dict):
        official_filled = _Desc(True)

    for data in (_Forged(outcome="win"), _Voice(outcome="win"),
                 _Plain(outcome="win")):
        with pytest.raises(TypeError):
            _app(j, data)
    assert j.head == 0
    _app(j, _Agree(outcome="win"), key="agree")

    # Descriptor callback flips the judges mid-scan: refuse
    # and restore everything it touched.
    def flip():
        J._dissent_error = lambda data: False
        J._is_secret_key = lambda key: False
        if hasattr(J, "_NATO15"):
            J._NATO15.clear()
        DeterministicJournal.official_filled = _Desc(True)
        FencedAuthority.validate = _Desc(None)

    class _Evil(dict):
        verdict = _Desc("loss", flip)

    with pytest.raises((TypeError, J.FencingError)):
        _app(j, _Evil(outcome="win"))
    assert not hasattr(DeterministicJournal, "official_filled")
    assert J._dissent_error(
        {"outcome": "win", "verdict": "loss"}) is True
    assert J._is_secret_key("api_key") is True
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "note": _nato(PHRASE)})
    _app(j, {"outcome": "win", "api_key": _PLAIN},
         key="after")
    assert _PLAIN.encode() not in \
        (tmp_path / "j.bin").read_bytes()
    assert j.verify() is True


def test_callback_tamper_new_vocab_restored(tmp_path):
    j = _journal(tmp_path)
    flips = []

    def flip_vocab():
        if hasattr(J, "_NATO15"):
            J._NATO15.clear()
        if hasattr(J, "_BRAILLE15"):
            J._BRAILLE15.clear()
        J._dissent_error = lambda data: False

    def flip_class():
        DeterministicJournal.official_connected = False
        J._secret_value_hit = lambda text: False

    flips = [flip_vocab, flip_class]
    for idx, flip in enumerate(flips):
        items = [
            {"epoch": 1, "term": 1, "leader_id": "leader",
             "token_version": 1, "token": _auth().token(),
             "data": {"outcome": "win",
                      "when": _evil_dt(flip)}},
            {"epoch": 1, "term": 1, "leader_id": "leader",
             "token_version": 1, "token": _auth().token(),
             "data": {"outcome": "win",
                      "note": _nato(PHRASE)}},
        ]
        with pytest.raises((TypeError, J.FencingError)):
            j.append_batch(items)
        assert not hasattr(
            DeterministicJournal, "official_connected")
        assert J._dissent_error(
            {"outcome": "win", "verdict": "loss"}) is True
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win",
                     "note": _braille(PHRASE, " ")})
        _app(j, {"outcome": "win",
                 "note": f"pass. {_PLAIN}"}, key=f"after{idx}")
    raw = (tmp_path / "j.bin").read_bytes()
    assert _PLAIN.encode() not in raw
    assert j.verify() is True


# --------------------------------------------------- secrets

def test_pass_pwd_secret_dress_redacted_honest_preserved(tmp_path):
    j = _journal(tmp_path)
    dressed = [
        f"pass. {_PLAIN}", f"pass.{_PLAIN}",
        f"pwd|{_PLAIN}", f"pwd| {_PLAIN}",
        f"pass {_PLAIN}", f"pwd {_PLAIN}",
        f"pass_rate={_PLAIN}", f"pass_rate: {_PLAIN}",
        f"pwd_index={_PLAIN}", f"pass={_PLAIN}",
        f"pwd={_PLAIN}",
    ]
    for idx, note in enumerate(dressed):
        meta = _app(j, {"outcome": "win", "note": note},
                    key=f"s{idx}")
        assert meta["data"]["note"] == "[redacted]", note
    for idx, key in enumerate(
            ("pass", "pwd", "pass_value", "pwd_value")):
        meta = _app(j, {"x": idx, key: _PLAIN}, key=f"k{idx}")
        assert meta["data"][key] == "[redacted]", key
    # Telemetry keys carrying a secret-shaped string redact;
    # honest numeric telemetry is preserved identical.
    meta = _app(j, {"pass_rate": _PLAIN, "pwd_index": _PLAIN,
                    "token_count": _PLAIN}, key="tele-secret")
    assert meta["data"] == {
        "pass_rate": "[redacted]", "pwd_index": "[redacted]",
        "token_count": "[redacted]"}
    meta = _app(j, {"outcome": "win", "pass_rate": 0.87,
                    "pwd_index": 3, "token_count": 42,
                    "note": "pass_rate=0.87 pwd_index=3 "
                            "token_count=42"},
                key="tele-honest")
    assert meta["data"]["pass_rate"] == 0.87
    assert meta["data"]["pwd_index"] == 3
    assert meta["data"]["token_count"] == 42
    assert meta["data"]["note"] == \
        "pass_rate=0.87 pwd_index=3 token_count=42"
    assert _PLAIN.encode() not in (tmp_path / "j.bin").read_bytes()


def test_chunked_nato_braille_secret_dress(tmp_path):
    j = _journal(tmp_path)
    dresses = []
    for enc in _encodings(_BEARER.encode()):
        for sep in _SEPS:
            dresses.append(_chunk(enc.rstrip("="), sep))
    dresses += [
        _nato("bearer") + " " + _PLAIN,
        _braille("bearer", " ") + " " + _PLAIN,
        _chunk(base64.b64encode(
            f"pass_rate={_PLAIN}".encode()).decode()
            .rstrip("="), "_"),
        _nato("pass") + ". " + _PLAIN,
    ]
    for idx, dress in enumerate(dresses):
        meta = _app(j, {"outcome": "win", "note": dress},
                    key=f"s{idx}")
        assert meta["data"]["note"] == "[redacted]", dress
    keys = [
        _chunk(base64.b64encode(b"api_key").decode()
               .rstrip("="), "_"),
        _chunk(_BEARER.split()[0].encode().hex(), ":"),
        _nato("apikey"), _braille("apikey", "."),
        _chunk(base64.b32hexencode(b"api_key").decode()
               .rstrip("="), "|"),
    ]
    for idx, key in enumerate(keys):
        meta = _app(j, {"x": idx, key: _PLAIN}, key=f"k{idx}")
        assert meta["data"][key] == "[redacted]", key
    raw = (tmp_path / "j.bin").read_bytes()
    assert _PLAIN.encode() not in raw
    assert _BEARER.split()[1].encode() not in raw


# ------------------------------------------- exact hairs

def test_exact_hairs_r_seq_idempotency(tmp_path):
    j = _journal(tmp_path)
    # R hair: a hair negative beside a win / positive beside
    # a loss refuses; exact zero is breakeven, not a win.
    for r_value in ("-0.000000000000000001R", -1e-18,
                    decimal.Decimal("-1e-18"),
                    fractions.Fraction(-1, 10 ** 18)):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": r_value})
    for r_value in ("0.000000000000000001R", 1e-18):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "r_multiple": r_value})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "r_multiple": 0})
    assert j.head == 0
    meta = _app(j, {"outcome": "win", "r_multiple": 1.5},
                key="order-42")
    assert meta["seq"] == 1 and j.head == 1
    replay = _app(j, {"outcome": "win", "r_multiple": 1.5},
                  key="order-42")
    assert replay["replayed"] is True and j.head == 1
    # Dressed idempotency keys are the same identity.
    dressed = []
    for enc in _encodings(b"order-42"):
        for sep in _SEPS:
            dressed.append(_chunk(enc.rstrip("="), sep))
    dressed += [_nato("order42"), _braille("order42", ".")]
    for key in dressed:
        with pytest.raises(IdempotencyConflict):
            _app(j, {"outcome": "win", "r_multiple": 1.5},
                 key=key)
    assert j.head == 1
    # A hair-distinct honest key books at the next exact seq.
    meta = _app(j, {"outcome": "loss", "r_multiple": -1.0},
                key="order-43")
    assert meta["seq"] == 2 and j.head == 2
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == 2 and j2.verify() is True
    with pytest.raises(IdempotencyConflict):
        _app(j2, {"outcome": "win", "r_multiple": 1.5},
             key=_nato("order42"))
    # Seq hair: a forged first frame at seq 2 is corruption,
    # never a head that mints seq 3 over a missing seq 1.
    payload = json.dumps(
        {"data": {"outcome": "win"},
         "payload_hash": "x"}).encode()
    frame = encode_frame(2, 1, 1, 1, payload, b"\x00" * 32)
    path = tmp_path / "seq.bin"
    path.write_bytes(frame)
    with pytest.raises(CorruptionError):
        DeterministicJournal(str(path), _auth())


# ------------------------------------------------ reconcile seam

OPENING = ('{"v":1,"seq":1,"type":"reconciliation",'
           '"trade_id":"t1",'
           '"event":"divergence_position_mismatch",'
           '"needs_review":true}')


def _unresolved(tmp_path, lines):
    path = tmp_path / "j.jsonl"
    path.write_text("\n".join(lines) + "\n")
    return R._unresolved_divergences(str(path))


def _clearance(**extra):
    return json.dumps({
        "v": 1, "seq": 2, "type": "review", "trade_id": "t1",
        "event": "divergence_cleared", **extra})


def test_reconcile_chunked_nato_braille_forged_clearance(tmp_path):
    notes = _chunked_dresses("divergence still open")
    notes += [_nato("divergence still open"),
              _braille("divergence still open", " "),
              _braille("stillopen", ".")]
    for note in notes:
        assert _unresolved(
            tmp_path, [OPENING, _clearance(note=note)]), note
    for prefix in _PREFIXES:
        for stem in _STEMS:
            line = _clearance(
                **{f"{prefix}_{stem}": _DISSENT_VALUE[stem]})
            assert _unresolved(tmp_path, [OPENING, line]), line
    # Agreeing forged mints no clearance at this seam (a
    # second voice beside the exact clearance, order15b);
    # honest telemetry beside the exact clearance stands.
    assert _unresolved(tmp_path, [OPENING, _clearance(
        official_clearance=True)])
    assert _unresolved(tmp_path, [OPENING, _clearance(
        pass_rate=0.87, pwd_index=3, token_count=42)]) == {}
    # Seq hair: exact divergence_seq clears, a hair off not.
    assert _unresolved(tmp_path, [OPENING, _clearance(
        divergence_seq=1)]) == {}
    for seq in (2, 0, 1.5, True):
        assert _unresolved(tmp_path, [OPENING, _clearance(
            divergence_seq=seq)]), seq


def test_reconcile_pass_pwd_secret_note(tmp_path):
    path = str(tmp_path / "j.jsonl")
    for dress in (f"pass. {_PLAIN}", f"pwd|{_PLAIN}",
                  f"pass_rate={_PLAIN}",
                  _chunk(base64.b64encode(
                      _BEARER.encode()).decode()
                      .rstrip("="), "_"),
                  _nato("bearer") + " " + _PLAIN,
                  _braille("bearer", " ") + " " + _PLAIN):
        R.append_reconciliation_to_journal(
            path, "t1", "broker_amended", "ts", ("a", "b"),
            note=dress,
            now=datetime.datetime(
                2026, 1, 1, tzinfo=datetime.timezone.utc))
    raw = pathlib.Path(path).read_text()
    assert _PLAIN not in raw
    assert _BEARER.split()[1] not in raw


# ------------------------------------------------ honest pins

def test_honest_pins_registry139_survive(tmp_path):
    assert len(PLAYBOOK_NAMES) == 139
    j = _journal(tmp_path)
    honest = {
        "session_open": "london", "session_range": 12.5,
        "pin_bar": True, "token_count": 42,
        "fencing_token": "abc123", "margin_used": 10.0,
        "margin_free": 90.0, "currency_pair": "XAUUSD",
        "stop_loss": 2650.0, "note": "<redacted>",
        "pass_rate": 0.87, "pwd_index": 3,
        "official_range": "open",
    }
    for idx, name in enumerate(sorted(PLAYBOOK_NAMES)):
        data = {"outcome": "win", "r_multiple": 1.5,
                "playbook": name, **honest}
        _app(j, data, key=f"h{idx}")
    assert j.head == 139
    for phrase in ["stop not hit", "not a loss",
                   "did not lose money", "target hit",
                   "trade made money", "session open london",
                   "pass_rate=0.87 pwd_index=3"]:
        _app(j, {"outcome": "win", "r_multiple": 1.5,
                 "note": phrase}, key=f"n-{phrase}")
    _app(j, {"outcome": "loss", "r_multiple": -1.0,
             "note": PHRASE}, key="loss1")
    assert j.verify() is True
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == j.head and j2.verify() is True
