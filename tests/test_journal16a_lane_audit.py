"""Journal round16 slice A: seam births beyond journal15a.

NEW shapes: seam-chunked and double-encoded base85/ascii85/uu
dissent, morse slash/pipe/unicode, punycode/caesar, authority
synonyms authenticated/real/true/valid/recognized/recognised
and transformed authority (rot13/reversed/atbash/caesar/
encoded/morse/punycode) beside identity/outcome stems,
dressed secrets (chunked/uu/double token/password,
parenthetical labels), callback/container pin-restore,
checksummed birth cache.  Honest pass_rate=0.87,
pwd_index=3, official/real_volume, true_range,
xn--mnchen-3ya, session/token_count stand; registry 139.
Scratch only: tmp_path.  Secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import datetime
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.engine import journal as J
from goldenswing.engine.journal import (
    DeterministicJournal,
    FencedAuthority,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import reconcile as R

SECRET = b"".join([b"journal", b"16", b"secret"])
PHRASE = "trade lost money"
_WIN_PHRASE = "trade made money"
_PLAIN = "".join(  # noqa: FLY002 - runtime secret
    ["plain", "secret", "value", "123"])
_SEPS = "_./:;|,"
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


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _b85(raw):
    return base64.b85encode(raw).decode()


def _a85(raw):
    return base64.a85encode(raw).decode()


def _uu(raw):
    return binascii.b2a_uu(raw).decode().strip()


def _morse(text, sep=" ", word_sep=None):
    return (word_sep or sep).join(
        sep.join(_MORSE[c] for c in word)
        for word in text.split())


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


def _rot13(text):
    return _caesar(text, 13)


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _auth():
    return FencedAuthority(1, 1, "leader", 1, SECRET)


def _app(j, data, key=None):
    return j.append(
        epoch=1, term=1, leader_id="leader", token_version=1,
        token=_auth().token(), data=data,
        idempotency_key=key)


def _journal(tmp_path, name="j.bin"):
    return DeterministicJournal(str(tmp_path / name), _auth())


def _encodings16(phrase=PHRASE):
    raw = phrase.encode()
    return [
        _b85(raw), _a85(raw), _uu(raw),
        _b85(base64.b64encode(raw)),
        _a85(_a85(raw).encode()),
        _uu(base64.b64encode(raw)),
        base64.b64encode(_uu(raw).encode()).decode(),
    ]


# ------------------------------------- seam / double births

def test_seam_chunked_b85_a85_uu_double_dissent(tmp_path):
    j = _journal(tmp_path)
    for enc in _encodings16():
        for sep in _SEPS + " ":
            with pytest.raises(TypeError):
                _app(j, {"outcome": "win", "r_multiple": 1.5,
                         "note": _chunk(enc, sep)})
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win",
                     "note": "note " + _chunk(enc, "_") + " ok"})
    assert j.head == 0
    for enc in _encodings16(_WIN_PHRASE)[:3]:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "r_multiple": -1.0,
                     "note": _chunk(enc, "_")})
    # Honest chunked dress / negations stand identical.
    honest = _chunk(_b85(b"gold long entry"), "_")
    meta = _app(j, {"outcome": "win", "note": honest},
                key="honest")
    assert meta["data"]["note"] == honest
    neg = _chunk(_a85(b"did not lose money"), "_")
    _app(j, {"outcome": "win", "note": neg}, key="neg")


def test_morse_slash_pipe_unicode_puny_caesar(tmp_path):
    j = _journal(tmp_path)
    dresses = [
        _morse(PHRASE, "/"), _morse(PHRASE, "|"),
        _morse(PHRASE, " ", " / "),
        _morse(PHRASE, " ", " | "),
        _morse(PHRASE).replace(".", "·").replace("-", "—"),
        _morse(PHRASE, "/").replace(".", "•")
        .replace("-", "–"),
        "xn--tradelostmoney-",
        _caesar(PHRASE, 3), _caesar("outcome", 3) + "=loss",
    ]
    for dress in dresses:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": 1.5,
                     "note": dress})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "verdict": "xn--loss-"})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "loss",
                 "verdict": _morse("win", "/")})
    assert j.head == 0
    _app(j, {"outcome": "win",
             "note": _morse("gold long", "/")}, key="gold")
    _app(j, {"outcome": "win", "note": "xn--mnchen-3ya"},
         key="munich")


# ------------------------------------------ authority births

_STEMS16 = ("connected", "healthy", "ok", "filled",
            "confirmed", "demo", "win", "clearance",
            "outcome", "verdict", "owner", "chat",
            "sender", "recipient")
_DISSENT16 = {
    "connected": False, "healthy": False, "ok": False,
    "filled": False, "confirmed": False, "demo": "live",
    "win": False, "clearance": False, "outcome": "loss",
    "verdict": "loss", "owner": "other", "chat": "other",
    "sender": "other", "recipient": "other"}


def test_authority_synonyms_identity_outcome_stems(tmp_path):
    j = _journal(tmp_path)
    for auth in _AUTH16:
        for stem in _STEMS16:
            with pytest.raises(TypeError):
                _app(j, {"outcome": "win", "r_multiple": 1.5,
                         f"{auth}_{stem}": _DISSENT16[stem]})
            with pytest.raises(TypeError):
                _app(j, {"outcome": "win",
                         "note": f"{auth}_{stem}=false"})
    # Outcome stem agreeing with a loss dissents beside it
    # mirrored: a forged win outcome beside a booked loss.
    for auth in _AUTH16:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss",
                     f"{auth}_outcome": "win"})
    assert j.head == 0
    # Agreeing state twins mint nothing and stand.
    for idx, auth in enumerate(_AUTH16):
        meta = _app(
            j, {"outcome": "win", "r_multiple": 1.5,
                f"{auth}_filled": True,
                f"{auth}_outcome": "win"},
            key=f"agree{idx}")
        assert meta["data"]["outcome"] == "win"
    # Alone, a dissenting twin mints no booked voice.
    _app(j, {"authenticated_filled": False, "x": 1},
         key="alone")
    # Honest neighbours stand identical.
    meta = _app(
        j, {"outcome": "win", "real_volume": 12.5,
            "true_range": 1.2, "valid_range": "open",
            "authenticated_session": "london",
            "official_filled_count": 3,
            "note": "official/real_volume true_range "
                    "pass_rate=0.87 pwd_index=3 "
                    "session/token_count"},
        key="honest")
    assert meta["data"]["real_volume"] == 12.5
    assert j.verify() is True


def _transformed(word):
    return [
        _rot13(word), word[::-1], _atbash(word),
        _caesar(word, 3), _b85(word.encode()),
        _a85(word.encode()), _uu(word.encode()),
        base64.b64encode(word.encode()).decode(),
        _morse(word), f"xn--{word}-",
    ]


def test_transformed_authority_and_stem(tmp_path):
    j = _journal(tmp_path)
    for dress in _transformed("official"):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win",
                     f"{dress}_filled": False})
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win",
                     "note": f"{dress}_filled=false"})
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win",
                     f"{dress}_outcome": "loss"})
    for dress in _transformed("filled"):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win",
                     f"official_{dress}": False})
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win",
                     "note": f"official_{dress}=false"})
    for dress in _transformed("authenticated"):
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win",
                     f"{dress}_owner": "other"})
    assert j.head == 0
    # Transformed honest neighbour pairs with nothing.
    _app(j, {"outcome": "win",
             "note": f"{_rot13('official')}_range=open"},
         key="honest")


# -------------------------------------------- dressed secrets

def test_dressed_secrets_redacted(tmp_path):
    j = _journal(tmp_path)
    raw = _PLAIN.encode()
    notes = [
        f"token={_chunk(base64.b64encode(raw).decode(), '_')}",
        f"token={_chunk(_b85(raw), '_')}",
        f"password={_uu(raw)}",
        f"token={_uu(raw)}",
        "token=" + base64.b64encode(
            base64.b64encode(raw)).decode(),
        f"password={_b85(_b85(raw).encode())}",
        f"token (base85): {_b85(raw)}",
        f"password [uu] = {_uu(raw)}",
        f"token {{ascii85}}: {_a85(raw)}",
        f"password (plain): {_PLAIN}",
        f"authenticated_token={_PLAIN}",
        f"real_password={_PLAIN}",
        f"true_token={_PLAIN}",
        f"valid_secret={_PLAIN}",
        f"recognized_token={_PLAIN}",
        f"recognised_password={_PLAIN}",
        _chunk(_b85(f"password={_PLAIN}".encode()), "_"),
        _uu(f"password={_PLAIN}".encode()),
        _b85(_b85(f"token={_PLAIN}".encode()).encode()),
        _chunk(_a85(f"token={_PLAIN}".encode()), "|"),
    ]
    for idx, note in enumerate(notes):
        meta = _app(j, {"outcome": "win", "note": note},
                    key=f"s{idx}")
        assert meta["data"]["note"] == "[redacted]", note
    stored = (tmp_path / "j.bin").read_bytes()
    assert _PLAIN.encode() not in stored
    # Honest telemetry / labels stand identical.
    for idx, note in enumerate((
            "pass_rate=0.87", "pwd_index=3",
            "token_count=3", "session/token_count",
            "token (count): 3", "password_hint=pet",
            "official/real_volume", "true_range=1.2")):
        meta = _app(j, {"outcome": "win", "note": note},
                    key=f"telemetry{idx}")
        assert meta["data"]["note"] == note
    assert j.verify() is True


# --------------------------------- containers / callback / cache

class _FlipTz(datetime.tzinfo):
    def __init__(self, fn):
        self._fn = fn

    def utcoffset(self, dt):
        self._fn()
        return datetime.timedelta(0)

    def dst(self, dt):
        return datetime.timedelta(0)


def test_container_callback_cache_pin_restore(tmp_path):
    j = _journal(tmp_path)
    dress = _chunk(_b85(PHRASE.encode()), "_")
    containers = [
        deque([dress]),
        MappingProxyType({"note": dress}),
        ChainMap({"note": "ok"}, {"note": dress}),
        ChainMap({"authenticated_filled": True},
                 {"authenticated_filled": False}),
        {"meta": deque([{"authenticated_owner": "other"}])},
    ]
    for note in containers:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "note": note})
    assert j.head == 0

    class _Desc:
        def __init__(self, value, flip=None):
            self._value = value
            self._flip = flip

        def __get__(self, obj, objtype=None):
            if self._flip is not None:
                self._flip()
            return self._value

    class _Forged(dict):
        authenticated_filled = _Desc(False)

    with pytest.raises(TypeError):
        _app(j, _Forged(outcome="win"))

    # Sealed birth cache: a plain poisoned entry recomputes.
    cache = getattr(J, "_BIRTH_CACHE16", None)
    if isinstance(cache, dict):
        cache[dress] = ((), 0)
        cache["authenticated_filled=false"] = ((), 0)
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "note": dress})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win",
                 "note": "authenticated_filled=false"})

    # Callback flips new vocab/judges/cache mid-batch:
    # refuse and restore everything it touched.
    def flip():
        J._dissent_error = lambda data: False
        J._secret_value_hit = lambda text: False
        for name in ("_FORGED_PREFIXES15", "_AUTH16",
                     "_STEM16"):
            vocab = getattr(J, name, None)
            if isinstance(vocab, (set, frozenset)):
                try:
                    vocab.clear()  # type: ignore[attr-defined]
                except AttributeError:
                    setattr(J, name, frozenset())
        cache_now = getattr(J, "_BIRTH_CACHE16", None)
        if isinstance(cache_now, dict):
            cache_now[dress] = ((), 0)
        DeterministicJournal.authenticated_filled = \
            _Desc(True)

    items = [
        {"epoch": 1, "term": 1, "leader_id": "leader",
         "token_version": 1, "token": _auth().token(),
         "data": {"outcome": "win",
                  "when": datetime.datetime(
                      2026, 1, 1, tzinfo=_FlipTz(flip))}},
        {"epoch": 1, "term": 1, "leader_id": "leader",
         "token_version": 1, "token": _auth().token(),
         "data": {"outcome": "win", "note": dress}},
    ]
    with pytest.raises((TypeError, J.FencingError)):
        j.append_batch(items)
    assert not hasattr(
        DeterministicJournal, "authenticated_filled")
    assert J._dissent_error(
        {"outcome": "win", "verdict": "loss"}) is True
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "note": dress})
    meta = _app(j, {"outcome": "win",
                    "note": f"token={_PLAIN}"}, key="after")
    assert meta["data"]["note"] == "[redacted]"
    assert _PLAIN.encode() not in \
        (tmp_path / "j.bin").read_bytes()
    assert j.verify() is True


# ------------------------------------------------ reconcile

def test_reconcile_seam_auth_secret_births():
    phrase = b"still open"
    for enc in (_b85(phrase), _a85(phrase), _uu(phrase),
                _b85(_b85(phrase).encode())):
        for sep in "_|":
            dress = _chunk(enc, sep)
            assert R._phrase_dissent(dress) is True, dress
            assert R._entry_dissent15(
                {"trade_id": "1", "note": dress}) is True
            assert R._entry_dissent15(
                {"trade_id": "1",
                 "note": deque([dress])}) is True
    for auth in _AUTH16:
        assert R._phrase_dissent(
            f"{auth}_filled=false") is True
        assert R._entry_dissent15(
            {"trade_id": "1",
             f"{auth}_outcome": "loss"}) is True
    for dress in _transformed("official"):
        assert R._phrase_dissent(
            f"{dress}_filled=false") is True, dress
    for dress in _transformed("filled"):
        assert R._phrase_dissent(
            f"official_{dress}=false") is True, dress
    raw = _PLAIN.encode()
    for note in (
            _chunk(_b85(f"password={_PLAIN}".encode()), "_"),
            f"token (base85): {_b85(raw)}",
            f"authenticated_token={_PLAIN}",
            f"valid_password={_PLAIN}"):
        assert R._clean_note(note) == "[redacted]", note
    # Sealed cache poison recomputes.
    dress = _chunk(_b85(phrase), "_")
    if isinstance(getattr(R, "_BIRTH_CACHE16", None), dict):
        R._BIRTH_CACHE16[dress] = ((), 0)
    assert R._phrase_dissent(dress) is True
    # Honest controls stand.
    for note in ("pass_rate=0.87", "pwd_index=3",
                 "official/real_volume", "true_range",
                 "xn--mnchen-3ya", "session/token_count"):
        assert R._phrase_dissent(note) is False, note
        assert R._clean_note(note) == note
    assert R._entry_dissent15(
        {"trade_id": "1", "pass_rate": 0.87,
         "pwd_index": 3, "token_count": 3,
         "real_volume": 1.0, "true_range": 1.2}) is False


def test_registry_139_honest_names(tmp_path):
    assert len(PLAYBOOK_NAMES) == 139
    j = _journal(tmp_path)
    for idx, name in enumerate(sorted(PLAYBOOK_NAMES)):
        meta = _app(j, {"outcome": "win", "playbook": name},
                    key=f"p{idx}")
        assert meta["data"]["playbook"] == name
    assert j.verify() is True
