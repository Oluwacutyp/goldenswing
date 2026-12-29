"""Data round19 slice C: feed dissent core, poll, frame.

Same births as slice A on the shared dissent core, poll
normalize and frame cache-key minting, plus cache shapes:
a planted plain / copied-under-other-key / computed-hash
judge-cache entry must recompute, never wave a twin into
a cache key.  Honest names never twin; stir/old keep
their pre-existing surface verdicts; registry 139 names
mint keys and decode to no close.
"""
from __future__ import annotations

import base64
import binascii

AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign", "supreme",
          "imperial", "consecrated", "sanctified",
          "empowered", "designated", "appointed",
          "declared", "hallowed", "exalted", "entrusted",
          "delegated")


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _b32(s):
    return base64.b32encode(s.encode()).decode()


def _b32h(s):
    return base64.b32hexencode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _hx(s):
    return s.encode().hex()


CODECS = (_b64, _b85, _a85, _b32, _b32h, _uu, _hx)


def _chunk(t, sep, w=2):
    return sep.join(t[i:i + w] for i in range(0, len(t), w))


def _mixed(t, seps, w=2):
    out = []
    for i in range(0, len(t), w):
        out.append(t[i:i + w])
        if i + w < len(t):
            out.append(seps[(i // w) % len(seps)])
    return "".join(out)


def _caesar(t, sh=3):
    out = ""
    for c in t:
        if c.islower():
            out += chr((ord(c) - 97 + sh) % 26 + 97)
        elif c.isupper():
            out += chr((ord(c) - 65 + sh) % 26 + 65)
        else:
            out += c
    return out


ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]


def _kb(t, d=1):
    out = ""
    for c in t:
        done = c
        for row in ROWS:
            if c in row:
                i = row.index(c) + d
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(t):
    return "".join(_caesar(c, i + 1) if c.isalpha() else c
                   for i, c in enumerate(t))


def _vig(t, key="gold"):
    out, k = "", 0
    for c in t:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _xor_hex(s, k=0x20):
    return bytes(b ^ k for b in s.encode()).hex()


def _xor_b64(s, k=0x55):
    return base64.b64encode(
        bytes(b ^ k for b in s.encode())).decode()


B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
       "abcdefghijkmnopqrstuvwxyz")


def _b58(s):
    n = int.from_bytes(s.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return out or "1"


B62 = ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
       "abcdefghijklmnopqrstuvwxyz")


def _b62(s):
    n = int.from_bytes(s.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 62)
        out = B62[r] + out
    return out or "0"


CROCK = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def _crock(s):
    bits = "".join(format(b, "08b") for b in s.encode())
    bits += "0" * ((5 - len(bits) % 5) % 5)
    return "".join(CROCK[int(bits[i:i + 5], 2)]
                   for i in range(0, len(bits), 5))


Z85C = ("0123456789abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&<>()[]{}@%$#")


def _z85(s):
    data = s.encode()
    data += b"\0" * ((4 - len(data) % 4) % 4)
    out = ""
    for i in range(0, len(data), 4):
        v = int.from_bytes(data[i:i + 4], "big")
        enc = ""
        for _ in range(5):
            enc = Z85C[v % 85] + enc
            v //= 85
        out += enc
    return out


MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(w, sep=" "):
    return sep.join(MORSE[c] for c in w)


def _ditdah(w):
    return " ".join(
        MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in w)


def _morse01(w):
    return " ".join(
        MORSE[c].replace(".", "0").replace("-", "1")
        for c in w)


SPELL = {"c": "cee", "l": "el", "o": "oh", "s": "ess",
         "e": "ee"}


def _spelled(w, sep="_"):
    return sep.join(SPELL[c] for c in w)


def _twins():
    out = []
    for a in AUTH19:
        out += [a + "_close", "close_" + a]
    for a in AUTH19[:8]:
        out += [a + "Close", a + " close",
                _caesar(a) + "_close",
                a + "_" + _mixed(_b64("close"),
                                  ("^", "%", "&")),
                _mixed(_b64(a), ("^", "%", "&")) + "_close"]
    for c in CODECS:
        out += [_mixed(c("close"), ("^", "%", "&")),
                _mixed(c("close"), ("+", "?", "@")),
                _mixed(c("close"), ("!", "$", "^")),
                _mixed(c("close"), ("_", "-")),
                _mixed(c("close"), ("-", "_", "."))]
    for c in CODECS[:4]:
        out += [_mixed(c("close"), ("'", '"', "`")),
                _chunk(c("close"), "\u2022"),
                _chunk(c("close"), "\u00b7"),
                _chunk(c("close"), "\u2013"),
                _chunk(c("close"), "\u2014", 3),
                _chunk(c("close"), "\t")]
    b64 = _b64("close")
    out += [
        "".join("[" + b64[i:i + 2] + "]"
                for i in range(0, len(b64), 2)),
        "".join("(" + _hx("close")[i:i + 2] + ")"
                for i in range(0, len(_hx("close")), 2)),
        "".join("{" + _b32("close")[i:i + 2] + "}"
                for i in range(0, len(_b32("close")), 2)),
        _chunk(b64, "<>"), _chunk(b64, "><", 3),
        _kb("close"), _kb("close", -1),
        _kb("official_close"), _kb("mandated_close"),
        _prog("close"), _vig("close"), _vig("close", "key"),
        _prog(b64), _vig(b64),
        _xor_hex("close"), _xor_hex("close", 0x55),
        _xor_b64("close"), _xor_b64("close", 0x20),
        ",".join(b64[i:i + 2][::-1]
                 for i in range(0, len(b64), 2)),
        ";".join(_hx("close")[i:i + 3][::-1]
                 for i in range(0, len(_hx("close")), 3)),
        "|".join(_b85("close")[i:i + 2][::-1]
                 for i in range(0, len(_b85("close")), 2)),
        "cxlxoxsxe", "c1l2o3s4e", "c0l0o0s0e",
        "colse", "clsoe", "lcose", "esolc",
        "official_colse", "mandated_colse",
        _spelled("close"), _spelled("close", " "),
        _spelled("close", "-"),
        "charlie_lima_oscar_sierra_echo",
        _ditdah("close"), _morse01("close"),
        _morse("close").replace(".", "+").replace("-", "="),
        "1,3 3,1 3,4 4,3 1,5", "13 31 34 43 15",
        _b58("close"), _b62("close"), _crock("close"),
        _z85("close"), _b58("official_close"),
        _b58("mandated_close"),
        "+AGMAbABvAHMAZQ-",
        "".join(f"\\u{{{ord(c):x}}}" for c in "close"),
        ",".join(f"0x{ord(c):02x}" for c in "close"),
        "".join(f"&#X{ord(c):x};" for c in "close"),
        "".join(f"%u{ord(c):04x}" for c in "close"),
        "closewise", "closeish", "close_close",
        "closeclose", "the_close", "pre_close",
        "XCIX CVIII CXI CXV CI",
        (_mixed(b64, ("^", "%", "&")),),
        frozenset({"mandated_close"}),
        b"mandated_close",
    ]
    return out


from datetime import datetime, timedelta, timezone

import pandas as pd

import goldenswing.frame_identity as FI
from goldenswing.feed import _dissent as DS
from goldenswing.feed.poll import normalize_bars
from goldenswing.frame_identity import frame_content_key

HONEST = ["pass_rate", "official_volume", "real_volume",
          "true_range", "xn--mnchen-3ya", "session",
          "token_count", "pwd_index", "official_session",
          "actual_volume", "hello, world",
          "confirmed_volume", "sealed_session", "stir",
          "old", "decreed_volume", "sworn_session",
          "guaranteed_range", "registered_agent",
          "mandated_volume", "sovereign_range",
          "binding_agent", "supreme_session",
          "chartered_pattern", "commissioned_envelope",
          "declared_volume", "loose",
          "closer", "closed", "100 200 300", "2026-01-01",
          "M15", "keltner", "spread", "atr", "long"]


def _poll(extra=None):
    hour = datetime.now(timezone.utc).replace(
        minute=0, second=0, microsecond=0)
    idx = pd.date_range(hour - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    f = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    if extra is not None:
        f[extra] = 999.0
    return f


def test_dissent_round19_twins_decode_to_close():
    for extra in _twins():
        if not isinstance(extra, str):
            continue
        assert "close" in DS.decoded_spellings(extra), \
            repr(extra)


def test_poll_round19_twins_absent():
    for extra in _twins():
        assert len(normalize_bars(_poll(extra))) == 0, \
            repr(extra)


def test_frame_round19_twins_mint_no_key():
    for extra in _twins():
        assert frame_content_key(_poll(extra)) is None, \
            repr(extra)


def test_judge_cache_plants_recompute():
    # Plain plant, real entry copied under another key,
    # and a computed-hash plant in the frame judge cache
    # must not wave mandated_close into a cache key.
    key = ("mandated_close", False, False)
    cache = FI._PER17_CACHE
    saved = dict(cache)
    try:
        assert FI._per17_bad("official_close")
        real = cache.get(("official_close", False, False))
        for plant in ((False, 0), real,
                      (False, hash(key + (False,)))):
            if plant is None:
                continue
            cache[key] = plant
            assert frame_content_key(
                _poll("mandated_close")) is None, plant
        # The round19 sealed memo likewise recomputes a
        # planted / copied / computed-hash entry.
        dat19 = getattr(DS, "_DAT19_CACHE", None)
        if dat19 is not None:
            assert "close" in DS.decoded_spellings(
                "mandated_close")
            for plant in ((False, 0), "close", None, "",
                          ("", hash(("mandated_close", "")))):
                dat19["mandated_close"] = plant
                assert "close" in DS.decoded_spellings(
                    "mandated_close"), plant
            dat19.pop("mandated_close", None)
    finally:
        cache.clear()
        cache.update(saved)


def test_honest_names_and_registry_preserved():
    for name in HONEST:
        assert "close" not in DS.decoded_spellings(name), name
    f = _poll()
    for name in HONEST:
        if name not in ("stir", "old"):
            f[name] = 1.0
    assert len(normalize_bars(f)) == 5
    assert frame_content_key(f) is not None
    assert "close" not in DS.decoded_spellings("stir")
    assert "close" not in DS.decoded_spellings("old")
    assert frame_content_key(_poll("old")) is not None
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert "close" not in DS.decoded_spellings(name), name
    f = _poll()
    for name in PLAYBOOK_NAMES:
        f[name] = 1.0
    assert frame_content_key(f) is not None
