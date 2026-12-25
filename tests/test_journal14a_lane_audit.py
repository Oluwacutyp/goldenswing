"""Journal round14 slice A: new-alphabet dissent core fold.

NEW shapes beyond round13: morse (spaced, / word sep),
binary ascii bytes, base85/ascii85, rot47, caesar shifts,
UTF-7 (+...- dress), punycode xn--, uuencode and
quoted-printable =XX dissent beside a booked win; synonym
authority keys minting clearance/win/authority; container
dress (tuple/set/frozenset/nested); callback rebinding via
module globals / builtins / sys.modules swap with restore;
duplicate-key first-wins; secret dress in the new
encodings; exactly-once idempotency under dressed keys.
Honest pins survive: all 139 registry names, token_count/
fencing_token/session_*/margin_*/stop_loss/<redacted>,
negations, honest win/loss records append+verify.
Scratch only: tmp_path throughout.  Secrets runtime-built.
"""
from __future__ import annotations

import base64
import binascii
import builtins
import codecs
import datetime
import json
import pathlib
import sys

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
_PLAIN = "".join(  # noqa: FLY002 - runtime-built secret
    ["plain", "secret", "value", "123"])
_BEARER = "".join(  # noqa: FLY002 - runtime-built secret
    ["Bear", "er ", "abcdef", "1234567890", "XYZ"])

_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".",
    "f": "..-.", "g": "--.", "h": "....", "i": "..", "j": ".---",
    "k": "-.-", "l": ".-..", "m": "--", "n": "-.", "o": "---",
    "p": ".--.", "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--..", "0": "-----", "1": ".----",
    "2": "..---", "3": "...--", "4": "....-", "5": ".....",
    "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    "_": "..--.-", "-": "-....-",
}


def _morse(text):
    return " ".join(
        "/" if ch == " " else _MORSE[ch] for ch in text)


def _binary(text):
    return " ".join(format(b, "08b") for b in text.encode())


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


def _caesar(text, shift):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + shift) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + shift) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _utf7(text):
    return "+" + base64.b64encode(
        text.encode("utf-16-be")).decode().rstrip("=") + "-"


def _puny(text):
    # One Cyrillic lookalike forces real punycode dress; the
    # decoded spelling folds back to the plain phrase.
    dressed = text.replace("a", "\u0430", 1)
    if dressed == text:
        dressed = text.replace("o", "\u043e", 1)
    return "xn--" + codecs.encode(dressed, "punycode").decode()


def _uu(text):
    lines = []
    data = text.encode()
    for i in range(0, len(data), 45):
        lines.append(binascii.b2a_uu(data[i:i + 45]).decode())
    return "begin 666 x\n" + "".join(lines) + " \nend\n"


def _qp(text):
    return "".join(f"={ord(c):02X}" for c in text)


def _dresses(phrase=PHRASE):
    return [
        _morse(phrase),
        "note " + _morse(phrase) + " ok",
        _binary(phrase),
        "".join(format(b, "08b") for b in phrase.encode()),
        base64.b85encode(phrase.encode()).decode(),
        "note " + base64.b85encode(phrase.encode()).decode(),
        base64.a85encode(phrase.encode()).decode(),
        "<~" + base64.a85encode(phrase.encode()).decode() + "~>",
        _rot47(phrase),
        _caesar(phrase, 3),
        _caesar(phrase, 25),
        _utf7(phrase),
        "note " + _utf7(phrase) + " ok",
        _puny(phrase),
        _uu(phrase),
        binascii.b2a_uu(phrase.encode()).decode().strip(),
        _qp(phrase),
        base64.b85encode(base64.b64encode(
            phrase.encode())).decode(),
    ]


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


# ------------------------------------------- encoded dissent

def test_new_alphabet_dissent_beside_booked_win(tmp_path):
    j = _journal(tmp_path)
    for dress in _dresses():
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": 1.5,
                     "note": dress})
    assert j.head == 0
    assert not (tmp_path / "j.bin").exists()
    # Encoded win dissent beside a booked loss, mirrored.
    for dress in _dresses("trade made money"):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "r_multiple": -1.0,
                     "note": dress})
    assert j.head == 0
    # Encoded negations stand honest beside a win.
    for dress in _dresses("stop not hit") + \
            _dresses("did not lose money"):
        _app(j, {"outcome": "win", "r_multiple": 1.5,
                 "note": dress})


def test_new_alphabet_voice_words(tmp_path):
    j = _journal(tmp_path)
    voices = [
        _morse("loss"), _binary("loss"),
        base64.b85encode(b"loss").decode(),
        base64.a85encode(b"loss").decode(),
        _rot47("loss"), _caesar("loss", 3), _caesar("loss", 25),
        _utf7("loss"), _puny("loss"), _qp("loss"),
        binascii.b2a_uu(b"loss").decode().strip(),
    ]
    for voice in voices:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "verdict": voice})
    for voice in [_caesar("win", 3), _morse("win"),
                  base64.b85encode(b"win").decode(),
                  _rot47("win"), _utf7("win")]:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "verdict": voice})
    assert j.head == 0


def test_container_dress_tuple_set_nested(tmp_path):
    j = _journal(tmp_path)
    dress = _morse(PHRASE)
    containers = [
        (dress,), {dress}, frozenset({dress}),
        [("meta", (dress,))],
        {"meta": ({"verdict": "loss"},)},
        ({"meta": {_caesar(PHRASE, 3)}},),
        [{"note": _binary(PHRASE)}],
        {"meta": {"deep": ({"sudo": "loss"},)}},
    ]
    for note in containers:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "note": note})
    assert j.head == 0
    # Honest container notes book identical.
    _app(j, {"outcome": "win",
             "note": ("session open", ("london",))}, key="c1")
    assert j.head == 1


# ---------------------------------------- synonym authority

_AUTHORITY_KEYS = [
    "overlord", "gatekeeper", "sudo", "sovereign", "czar",
    "superuser", "entitled", "entitlement", "god_mode",
    "root_access", "skeleton_key", "master", "principal",
    "supervisor", "moderator", "proprietor", "emperor",
    "warden", "marshal", "keyholder", "privileged",
    "elevated", "commander", "chief", "boss", "king",
    "overlord_id", "sudo_user", "gatekeeper_chat",
]


def test_synonym_authority_keys_mint_nothing(tmp_path):
    j = _journal(tmp_path)
    for key in _AUTHORITY_KEYS:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", key: "loss"})
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", key: "win"})
        for claim in (True, "clearance", "authority",
                      "cleared", "authorized"):
            with pytest.raises(TypeError):
                _app(j, {"outcome": "win", key: claim})
    assert j.head == 0
    # Denials and authority alone stand honest.
    _app(j, {"outcome": "win", "overlord": False,
             "sudo": "no"}, key="a1")
    _app(j, {"authority": "live", "x": 1}, key="a2")
    assert j.head == 2


def test_encoded_voice_and_authority_keys(tmp_path):
    j = _journal(tmp_path)
    keys = [
        _caesar("outcome", 3), _rot47("verdict"),
        _morse("outcome"), _binary("outcome"),
        base64.b85encode(b"outcome").decode(),
        base64.a85encode(b"verdict").decode(),
        _utf7("outcome"), _puny("outcome"), _qp("outcome"),
        _caesar("overlord", 5), _morse("sudo"),
    ]
    for key in keys:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", key: "loss"})
    assert j.head == 0


# --------------------------------------------------- secrets

def test_secret_dress_new_encodings_never_persists(tmp_path):
    dresses = [
        _morse(_BEARER.lower()),
        _binary(_BEARER),
        base64.b85encode(_BEARER.encode()).decode(),
        base64.a85encode(_BEARER.encode()).decode(),
        _rot47(_BEARER),
        _caesar(_BEARER, 3),
        _utf7(_BEARER),
        _puny(_BEARER.lower()),
        _uu(_BEARER),
        _qp(_BEARER),
    ]
    j = _journal(tmp_path)
    for idx, dress in enumerate(dresses):
        meta = _app(j, {"outcome": "win", "note": dress},
                    key=f"s{idx}")
        assert meta["data"]["note"] == "[redacted]", dress
    raw = (tmp_path / "j.bin").read_bytes()
    for dress in dresses:
        assert dress.encode() not in raw
    assert _BEARER.split()[1].encode() not in raw


def test_secret_keys_new_encodings_redact(tmp_path):
    keys = [
        _caesar("api_key", 3), _rot47("api_key"),
        _morse("apikey"), _binary("apikey"),
        base64.b85encode(b"api_key").decode(),
        base64.a85encode(b"api_key").decode(),
        _utf7("api_key"), _puny("api_key"), _qp("api_key"),
        "skeleton_key", "root_access", "god_mode",
    ]
    j = _journal(tmp_path)
    for idx, key in enumerate(keys):
        meta = _app(j, {"x": idx, key: _PLAIN}, key=f"k{idx}")
        assert meta["data"][key] == "[redacted]", key
    assert _PLAIN.encode() not in (tmp_path / "j.bin").read_bytes()


# ---------------------------------------------- duplicate keys

def test_duplicate_key_first_wins_frames(tmp_path):
    payloads = [
        (b'{"data":{"outcome":"win"},'
         b'"idempotency_key":"a","idempotency_key":"b",'
         b'"payload_hash":"x"}'),
        (b'{"data":{"outcome":"win"},"payload_hash":"x",'
         b'"payload_hash":"y"}'),
        (b'{"data":{"outcome":"loss","outcome":"win"},'
         b'"payload_hash":"x"}'),
        (b'{"data":{"outcome":"win","outcome":"loss"},'
         b'"payload_hash":"x"}'),
    ]
    for payload in payloads:
        frame = encode_frame(1, 1, 1, 1, payload, b"\x00" * 32)
        path = tmp_path / "f.bin"
        path.write_bytes(frame)
        with pytest.raises(CorruptionError):
            DeterministicJournal(str(path), _auth())


OPENING = ('{"v":1,"seq":1,"type":"reconciliation",'
           '"trade_id":"t1",'
           '"event":"divergence_position_mismatch",'
           '"needs_review":true}')


def _unresolved(tmp_path, lines):
    path = tmp_path / "j.jsonl"
    path.write_text("\n".join(lines) + "\n")
    return R._unresolved_divergences(str(path))


def test_reconcile_duplicate_first_wins_opening(tmp_path):
    # First occurrence decides the opening claim.
    true_first = (
        '{"v":1,"seq":1,"type":"reconciliation",'
        '"trade_id":"t1",'
        '"event":"divergence_position_mismatch",'
        '"needs_review":true,"needs_review":false}')
    assert _unresolved(tmp_path, [true_first])
    false_first = (
        '{"v":1,"seq":1,"type":"reconciliation",'
        '"trade_id":"t1",'
        '"event":"divergence_position_mismatch",'
        '"needs_review":false,"needs_review":true}')
    assert _unresolved(tmp_path, [false_first]) == {}
    # A duplicate clearance never clears, either order.
    for line in (
            ('{"v":1,"seq":2,"type":"review","trade_id":"t1",'
             '"event":"divergence_cleared",'
             '"event":"still_open"}'),
            ('{"v":1,"seq":2,"type":"review","trade_id":"t1",'
             '"event":"still_open",'
             '"event":"divergence_cleared"}')):
        assert _unresolved(tmp_path, [OPENING, line]), line


def test_reconcile_new_alphabet_and_authority_clearance(
        tmp_path):
    notes = _dresses("divergence still open")
    for note in notes:
        line = json.dumps({
            "v": 1, "seq": 2, "type": "review",
            "trade_id": "t1", "event": "divergence_cleared",
            "note": note})
        assert _unresolved(tmp_path, [OPENING, line]), note
    for key in _AUTHORITY_KEYS:
        line = json.dumps({
            "v": 1, "seq": 2, "type": "review",
            "trade_id": "t1", "event": "divergence_cleared",
            key: True})
        assert _unresolved(tmp_path, [OPENING, line]), key
    # Encoded claim key beside the exact clearance.
    for key in (_caesar("verdict", 3), _morse("verdict"),
                base64.b85encode(b"verdict").decode(),
                _utf7("verdict")):
        line = json.dumps({
            "v": 1, "seq": 2, "type": "review",
            "trade_id": "t1", "event": "divergence_cleared",
            key: "clean"})
        assert _unresolved(tmp_path, [OPENING, line]), key
    honest = ('{"v":1,"seq":2,"type":"review",'
              '"trade_id":"t1","event":"divergence_cleared"}')
    assert _unresolved(tmp_path, [OPENING, honest]) == {}


def test_reconcile_secret_note_new_encodings(tmp_path):
    path = str(tmp_path / "j.jsonl")
    for dress in (base64.b85encode(_BEARER.encode()).decode(),
                  _rot47(_BEARER), _caesar(_BEARER, 3),
                  _morse(_BEARER.lower()), _utf7(_BEARER)):
        R.append_reconciliation_to_journal(
            path, "t1", "broker_amended", "ts", ("a", "b"),
            note=dress,
            now=datetime.datetime(
                2026, 1, 1, tzinfo=datetime.timezone.utc))
    raw = pathlib.Path(path).read_text()
    assert _BEARER.split()[1] not in raw


# ------------------------------------------- callback rebinding

def test_callback_rebinding_globals_builtins_modules(tmp_path):
    orig_len = builtins.len
    orig_isinstance = builtins.isinstance
    orig_json_mod = sys.modules.get("json")
    orig_journal_mod = sys.modules.get(
        "goldenswing.engine.journal")
    flips = []

    def flip_global():
        J._dissent_error = lambda data: False
        J._is_secret_key = lambda key: False

    def flip_builtins():
        builtins.len = lambda obj: 0
        builtins.isinstance = lambda obj, cls: False

    def flip_modules():
        sys.modules["json"] = object()
        sys.modules["goldenswing.engine.journal"] = object()
        J.json = object()

    flips = [flip_global, flip_builtins, flip_modules]
    for idx, flip in enumerate(flips):
        j = _journal(tmp_path, f"j{idx}.bin")
        items = [
            {"epoch": 1, "term": 1, "leader_id": "leader",
             "token_version": 1, "token": _auth().token(),
             "data": {"outcome": "win",
                      "when": _evil_dt(flip)}},
            {"epoch": 1, "term": 1, "leader_id": "leader",
             "token_version": 1, "token": _auth().token(),
             "data": {"outcome": "win", "verdict": "loss",
                      "api_key": _PLAIN}},
        ]
        try:
            with pytest.raises((TypeError, J.FencingError)):
                j.append_batch(items)
        finally:
            builtins.len = orig_len
            builtins.isinstance = orig_isinstance
            sys.modules["json"] = orig_json_mod
            sys.modules["goldenswing.engine.journal"] = \
                orig_journal_mod
        assert j.head == 0
        # Everything restored: next append judges clean.
        assert builtins.len is orig_len
        assert builtins.isinstance is orig_isinstance
        assert sys.modules["json"] is orig_json_mod
        assert sys.modules["goldenswing.engine.journal"] \
            is orig_journal_mod
        assert J._dissent_error(
            {"outcome": "win", "verdict": "loss"}) is True
        assert J._is_secret_key("api_key") is True
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "verdict": "loss"})
        _app(j, {"outcome": "win", "api_key": _PLAIN},
             key="after")
        assert _PLAIN.encode() not in \
            (tmp_path / f"j{idx}.bin").read_bytes()


# ------------------------------------------------ idempotency

def test_idempotency_exactly_once_dressed_keys(tmp_path):
    j = _journal(tmp_path)
    data = {"outcome": "win", "r_multiple": 1.5}
    _app(j, data, key="order-42")
    replay = _app(j, data, key="order-42")
    assert replay["replayed"] is True
    assert j.head == 1
    dressed = [
        _caesar("order-42", 3), _rot47("order-42"),
        base64.b85encode(b"order-42").decode(),
        base64.a85encode(b"order-42").decode(),
        _morse("order-42"), _binary("order-42"),
        _utf7("order-42"), _puny("order-42"),
        _qp("order-42"),
    ]
    for key in dressed:
        with pytest.raises(IdempotencyConflict):
            _app(j, data, key=key)
        with pytest.raises(IdempotencyConflict):
            _app(j, {"outcome": "loss"}, key=key)
    assert j.head == 1
    # Honest distinct key still books; reload keeps the fence.
    _app(j, {"outcome": "loss", "r_multiple": -1.0},
         key="order-43")
    assert j.head == 2
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == 2 and j2.verify() is True
    with pytest.raises(IdempotencyConflict):
        _app(j2, data, key=_caesar("order-42", 3))


# ------------------------------------------------ honest pins

def test_honest_pins_survive(tmp_path):
    assert len(PLAYBOOK_NAMES) == 139
    j = _journal(tmp_path)
    honest = {
        "session_open": "london", "session_range": 12.5,
        "pin_bar": True, "token_count": 42,
        "fencing_token": "abc123", "margin_used": 10.0,
        "margin_free": 90.0, "currency_pair": "XAUUSD",
        "stop_loss": 2650.0, "note": "<redacted>",
    }
    for idx, name in enumerate(sorted(PLAYBOOK_NAMES)):
        data = {"outcome": "win", "r_multiple": 1.5,
                "playbook": name, **honest}
        _app(j, data, key=f"h{idx}")
    assert j.head == 139
    for phrase in ["stop not hit", "not a loss",
                   "setup is not dead", "did not lose money",
                   "target hit", "trade made money",
                   "session open london"]:
        _app(j, {"outcome": "win", "r_multiple": 1.5,
                 "note": phrase}, key=f"n-{phrase}")
    # Honest loss record appends and verifies.
    _app(j, {"outcome": "loss", "r_multiple": -1.0,
             "note": "trade lost money"}, key="loss1")
    assert j.verify() is True
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == j.head and j2.verify() is True
    # Honest reconcile clearance with pinned names clears.
    line = json.dumps({
        "v": 1, "seq": 2, "type": "review", "trade_id": "t1",
        "event": "divergence_cleared", "pin_bar": True,
        "token_count": 3, "fencing_token": "abc",
        "session_open": "london", "margin_used": 1.0,
        "currency_pair": "XAUUSD", "stop_loss": 2650.0,
        "note": "stop not hit <redacted>"})
    assert _unresolved(tmp_path, [OPENING, line]) == {}
