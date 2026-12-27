"""Charts round16 slice A: engine/tiles/structure/studies/_mpl/desk/signal_view/signal_model.

NEW beyond charts15a/web16: comma/space-seamed chunked
b85/a85/uu/b64/hex/b32/b32hex dissent single+double,
morse pipe/unicode, atbash/reversed/caesar shadow,
full authority synonym set + transformed head/tail
twins, dressed secrets, container/descriptor stored
dissent, sealed-cache poisoning, callback tamper.
Honest pass_rate/pwd_index/real_volume/true_range/
xn--mnchen-3ya/session/token_count and comma prose
stand; negations stand; registry 139.  Secrets
runtime-assembled only.
"""
import base64
import binascii

SECRET = "hunter" + "2secretvalue99"
_MORSE = {c: code for c, code in zip(
    "abcdefghijklmnopqrstuvwxyz",
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --..".split())}
_AUTH16 = ("authenticated", "certified", "endorsed",
           "approved", "legitimate", "trusted", "real",
           "true", "valid", "canonical", "authoritative",
           "accredited", "attested", "sanctioned", "vetted",
           "proven", "recognized", "recognised",
           "validated", "authorised", "authorized",
           "authentic", "definitive", "legit", "officially")


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _uu(text):
    return binascii.b2a_uu(text.encode()).decode().strip()


def _enc(name, text):
    raw = text.encode()
    if name == "b85":
        return base64.b85encode(raw).decode()
    if name == "a85":
        return base64.a85encode(raw).decode()
    if name == "uu":
        return _uu(text)
    if name == "b64":
        return base64.b64encode(raw).decode()
    if name == "hex":
        return raw.hex()
    if name == "b32":
        return base64.b32encode(raw).decode()
    return base64.b32hexencode(raw).decode()


def _dresses(phrase):
    """Comma/space-seamed chunked dress, single + double."""
    out = []
    for name in ("b85", "a85", "uu", "b64", "hex", "b32",
                 "b32hex"):
        inner = _enc(name, phrase)
        for sep in (",", " "):
            out.append(_chunk(inner, sep))
            if len(inner) <= 45:
                out.append(_chunk(_enc(name, inner), sep))
    return out


def _morse(phrase, letter=" ", word=" / "):
    return word.join(
        letter.join(_MORSE[c] for c in part)
        for part in phrase.split())


def _morse_dresses(phrase):
    return [
        _morse(phrase, " ", " | "),
        _morse(phrase, "|", " | "),
        _morse(phrase, "/", " // "),
        _morse(phrase).replace(".", "·").replace("-", "—"),
        _morse(phrase, " ", " | ").replace(
            ".", "•").replace("-", "−"),
    ]


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in text)


def _atbash(text):
    return "".join(
        chr(219 - ord(c)) if c.islower() else c
        for c in text)


def _transformed(phrase):
    return [_caesar(phrase, 3), _caesar(phrase, 13),
            _atbash(phrase), phrase[::-1],
            " ".join(w[::-1] for w in phrase.split())]


_HONEST = (
    "session range held", "pass_rate=0.87", "pwd_index=3",
    "real_volume=10", "true_range=2.5", "valid_range=3.5",
    "xn--mnchen-3ya", "token_count=42",
    "official_session=london", "authenticated_session=ok",
    "confirmed_high=2010.5", "gold, silver, session range",
    "1,499.9 volume, range held", "session london",
    "official volume", "real volume rising",
    "recognized_pattern", "official_range")

# ------------------------------------------------------------- A
from collections import ChainMap, deque
from types import MappingProxyType

import numpy as np
import pandas as pd

from goldenswing.charts import _mpl
from goldenswing.charts import desk as D
from goldenswing.charts import engine as E
from goldenswing.charts import signal_model as SM
from goldenswing.charts import signal_view as SV
from goldenswing.charts import structure as S
from goldenswing.charts import studies as ST
from goldenswing.charts import tiles as T
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES


def _frame(n=30):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h",
                        tz="UTC")
    c = np.linspace(2000.0, 2000.0 + n - 1, n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2,
         "close": c + 1, "volume": 10.0}, index=idx)


def _outs(shape):
    return (E._text(shape, 512), S._text(shape, 512),
            T._text(shape, 512), _mpl.scrub15(shape),
            SM._safe_text(shape, 512))


def _bool_outs(shape):
    return (_mpl.dissent14(shape), D._text15(shape),
            SV._dissent14(shape))


def test_comma_space_chunked_dissent_never_rides():
    for phrase in ("do not take", "not filled",
                   "shadow only"):
        for encoded in _dresses(phrase):
            shape = f"TAKE {encoded}"
            assert all(_bool_outs(shape)), shape
            assert _mpl.dissent14({"note": encoded}), shape
            for out in _outs(shape):
                assert encoded[:8] not in out, (shape, out)
            assert ST.study_series(
                _frame(), "bollinger",
                {"period": 5, "note": encoded}) is None


def test_morse_unicode_transformed_dissent():
    for phrase in ("do not take", "shadow only",
                   "not filled"):
        for encoded in (_morse_dresses(phrase)
                        + _transformed(phrase)):
            shape = f"TAKE {encoded}"
            assert _mpl.dissent14(shape), shape
            assert D._text15(shape), shape
            for out in _outs(shape):
                assert encoded[:8] not in out, (shape, out)


def test_forged_synonym_and_transformed_twins():
    for pre in _AUTH16:
        for suf, val in (("connected", "false"),
                         ("ok", "false"), ("demo", "live"),
                         ("filled", "unfilled"),
                         ("win", "loss"), ("fresh", "stale")):
            shape = f"{pre}_{suf}={val} TAKE"
            assert _mpl.dissent14(shape), shape
            assert _mpl.dissent14(
                {f"{pre}_{suf}": val}), shape
            for out in _outs(shape):
                assert pre not in out, (shape, out)
        # agreeing twin mints nothing, scrubbed from text
        shape = f"{pre}_connected=true session range"
        assert not _mpl.dissent14(
            {f"{pre}_connected": True}), shape
        for out in _outs(shape):
            assert pre not in out, (shape, out)
    for shape in (
            f"{_uu('official')}_connected=false TAKE",
            (f"official_{_chunk(_enc('b85', 'demo'), ',')}"
            "=live TAKE"),
            (f"{_chunk(_enc('b64', 'official'), ',')}"
            "_connected=false TAKE"),
            f"{_morse('official', '|')}_connected=false",
            f"{_caesar('official', 3)}_connected=false",
            "laiciffo_connected=false TAKE",
            f"official_{_uu('connected')}=false TAKE",
            "endorsed_open=false TAKE",
            "approved_clearance=false TAKE"):
        assert _mpl.dissent14(shape), shape
        assert D._text15(shape), shape


def test_secret_dress_never_leaks_honest_preserved():
    shapes = [
        f"{_chunk(_enc('b85', 'password'), ',')} {SECRET}",
        f"{_chunk(_enc('uu', 'token'), ' ')}={SECRET}",
        f"authenticated_pass={SECRET}",
        f"pass_rate={SECRET}",
        f"password={_chunk(_enc('a85', SECRET), ',')}",
        f"password={_chunk(_enc('uu', SECRET), ' ')}",
        f"(base85) token={_chunk(_enc('b85', SECRET), ',')}",
    ]
    for shape in shapes:
        assert _mpl.dissent14(shape), shape
        for out in _outs(shape):
            assert SECRET not in out, (shape, out)
            assert SECRET[:6] not in out, (shape, out)
    combined = "pass_rate=0.87 pwd_index=3 token_count=5"
    assert SM._safe_text(combined, 256) == combined
    for honest in _HONEST:
        assert not _mpl.dissent14(honest), honest
        assert not D._text15(honest), honest
        assert honest.split("=")[0] in _mpl.scrub15(honest)


def test_container_and_descriptor_stored_dissent():
    encoded = _dresses("do not take")[0]
    for value in (deque([encoded]),
                  ChainMap({"note": "session"},
                           {"note": encoded}),
                  MappingProxyType({"note": encoded}),
                  {"certified_connected": False},
                  {"note": {"authenticated_ok": False}}):
        assert _mpl.dissent14(value), value
        assert _mpl.dissent14({"note": value}), value

    class Forged:
        certified_connected = False

    assert _mpl.dissent14(Forged())


def test_negation_stands_dissent_beside_binds():
    for phrase in ("not halted", "never frozen",
                   "kill switch off"):
        for encoded in _dresses(phrase)[:6]:
            assert not _mpl.dissent14(
                {"note": encoded}), (phrase, encoded)
    shape = _dresses("not halted")[0] + " " + \
        _dresses("do not take")[0]
    assert _mpl.dissent14(shape), shape


def test_callback_tamper_and_cache_poison():
    import goldenswing.charts._seam16 as seam
    shape = f"TAKE {_dresses('do not take')[0]}"
    orig = seam.taint16
    try:
        seam.taint16 = lambda *a, **k: False
        assert _mpl.dissent14(shape), shape
        assert shape[:12] not in _mpl.scrub15(shape)
    finally:
        seam.taint16 = orig
    # plain-planted seam cache never serves clean
    seam._CACHE16[shape] = False
    seam._CACHE16[shape] = (False, False, False, False)
    try:
        assert _mpl.dissent14(shape), shape
    finally:
        seam._CACHE16.pop(shape, None)
    # desk verdict cache poisoned both ways
    D._CACHE15[shape] = False
    D._CACHE15["session range held"] = True
    try:
        assert D._text15(shape), shape
        assert not D._text15("session range held")
    finally:
        D._CACHE15.pop(shape, None)
        D._CACHE15.pop("session range held", None)


def test_honest_registry_and_invariants():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert not _mpl.dissent14({"note": name}), name
        assert name in _mpl.scrub15(name), name
