"""Data round18 slice C: feed dissent core, poll, frame.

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
import codecs
from datetime import datetime, timedelta, timezone

import pandas as pd

import goldenswing.frame_identity as FI
from goldenswing.feed import _dissent as DS
from goldenswing.feed.poll import normalize_bars
from goldenswing.frame_identity import frame_content_key

HOUR = datetime.now(timezone.utc).replace(
    minute=0, second=0, microsecond=0)

ENC = {
    "b64": lambda w: base64.b64encode(w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(w.encode()).decode(),
    "a85": lambda w: base64.a85encode(w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(
        w.encode()).decode().strip(),
}
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")


def _chunk(s, sep=",", k=2):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


def _mixed(s, seps=(",", ";", "|"), k=2):
    out = []
    for i in range(0, len(s), k):
        out.append(s[i:i + k])
        if i + k < len(s):
            out.append(seps[(i // k) % len(seps)])
    return "".join(out)


def _mixed_width(s):
    seps = [",", ";", "|", "~"]
    out, i, k = [], 0, 0
    while i < len(s):
        w = 2 if k % 2 == 0 else 3
        out.append(s[i:i + w])
        i += w
        if i < len(s):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _caesar(s, sh=3):
    out = ""
    for c in s:
        if c.islower():
            out += chr((ord(c) - 97 + sh) % 26 + 97)
        elif c.isupper():
            out += chr((ord(c) - 65 + sh) % 26 + 65)
        else:
            out += c
    return out


def _atbash(s):
    return s.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _rot47(s):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in s)


def _twins():
    out = []
    for enc in ENC.values():
        single = enc("close")
        out += [_mixed(single), _mixed(single, k=3),
                _mixed(single, ("~", "*", "#")),
                _mixed(single, ("/", ":", ".")),
                _mixed_width(single),
                ",".join(_chunk(single).split(",")[::-1])]
    b64 = ENC["b64"]("close")
    out += [
        _caesar(b64), _atbash(b64), b64[::-1],
        codecs.encode(ENC["b85"]("close"), "rot_13"),
        _rot47(b64), _caesar(ENC["hex"]("close")),
        _atbash(ENC["hex"]("close")),
        "=63=6c=6f=73=65", "63:6c:6f:73:65",
        "63 6c 6f 73 65", "63-6c-6f-73-65",
        "0x" + ENC["hex"]("close"),
        "99 108 111 115 101", "99,108,111,115,101",
        "01100011 01101100 01101111 01110011 01100101",
        "143 154 157 163 145",
        "cclloosse", "cclloossee", "cls", "ffcl_cls",
        "osecay", "losecay", "official_osecay",
        "c_l_o_s_e", "c.l.o.s.e", "c-l-o-s-e",
        "c l o s e",
        "-.-.~.-..~---~...~.", "-.-.*.-..*---*...*.",
        "-.-.#.-..#---#...#.", "-.-.:.-..:---:...:.",
        "-.-.\\.-..\\---\\...\\.", "_._.~._..~___~...~.",
        ("official_cl\u043ese").encode("idna").decode(),
        "official_cl\u043ese",
        (_mixed(b64),), frozenset({"decreed_close"}),
        b"decreed_close",
    ]
    for w in AUTH18:
        out += [w + "_close", "close_" + w,
                _caesar(w) + "_close",
                w + "_" + _mixed(b64)]
    return out



def _poll(extra=None):
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    f = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    if extra is not None:
        f[extra] = 999.0
    return f


def test_dissent_round18_twins_decode_to_close():
    for extra in _twins():
        if not isinstance(extra, str):
            continue
        assert "close" in DS.decoded_spellings(extra), \
            repr(extra)


def test_poll_round18_twins_absent():
    for extra in _twins():
        assert len(normalize_bars(_poll(extra))) == 0, \
            repr(extra)


def test_frame_round18_twins_mint_no_key():
    for extra in _twins():
        assert frame_content_key(_poll(extra)) is None, \
            repr(extra)


def test_judge_cache_plants_recompute():
    # Plain plant, real entry copied under another key,
    # and a computed-hash plant in the frame judge cache
    # must not wave decreed_close into a cache key.
    key = ("decreed_close", False, False)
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
                _poll("decreed_close")) is None, plant
        # The round18 sealed memo likewise recomputes a
        # planted / copied entry.
        dat18 = getattr(DS, "_DAT18_CACHE", None)
        if dat18 is not None:
            assert "close" in DS.decoded_spellings(
                "decreed_close")
            for plant in ((False, 0), "close", None):
                dat18["decreed_close"] = plant
                assert "close" in DS.decoded_spellings(
                    "decreed_close"), plant
            dat18.pop("decreed_close", None)
    finally:
        cache.clear()
        cache.update(saved)


def test_honest_names_and_registry_preserved():
    honest = ["pass_rate", "official_volume", "real_volume",
              "true_range", "xn--mnchen-3ya", "session",
              "token_count", "pwd_index", "official_session",
              "actual_volume", "hello, world", "price, volume",
              "confirmed_volume", "sealed_session",
              "decreed_volume", "sworn_session",
              "guaranteed_range", "registered_agent",
              "100 200 300", "2026-01-01", "M15", "keltner",
              "spread", "atr", "long"]
    for name in honest:
        assert "close" not in DS.decoded_spellings(name), name
    f = _poll()
    for name in honest:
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
