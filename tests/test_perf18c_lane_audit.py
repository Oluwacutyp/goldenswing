"""Perf18 slice C: hierarchy prep + live/zones caches.

A round18-dressed cache/stamp identity (authority18 /
mixed-seam / transform-of-encoded / codepoint / word-
variant stem) served a correctly-sealed planted entry
on 4ac1ca86 (hierarchy RED 52/54, zones RED 37/38).
Dressed identity never mints or serves, even correctly
sealed; honest kinds, timeframes, stamps and all 139
registry names stand.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs

import pytest

from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import zones as Z
from goldenswing.playbooks import hierarchy as H

_SECRET = "hunter" + "2secret" + "x9"
_AUTH18 = ("decreed", "ordained", "blessed", "anointed",
           "canonized", "enshrined", "promulgated",
           "gazetted", "countersigned", "sworn",
           "underwritten", "guaranteed", "warranted",
           "crowned", "enthroned", "initialled",
           "pledged", "bonded")
_STEMS = ("close", "direction", "connected", "live",
          "demo", "healthy", "ok", "confirmed", "filled",
          "frame", "cache", "zone", "level", "signal",
          "entry", "verdict", "open", "fresh", "owner",
          "mirror", "identity", "status", "clearance",
          "qualified", "eligible", "halted", "trend")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "registered_agent",
           "xn--mnchen-3ya", "session_open",
           "official_range", "recognized_pattern",
           "official_session=london", "session range held",
           "chart_count=12", "valid_range=3.5",
           "decreed_volume=5", "guaranteed_range=1.2",
           "crowned_agent note", "licensed_agent",
           "stamped_volume=5", "notarized_agent",
           "valid_volume=5", "official_pattern",
           "registered_pattern", "decreed_session",
           "sworn_pattern", "bonded_envelope",
           "frame_sound", "direction", "close",
           "2026-01-01", "M15", "keltner")


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _b32(s):
    return base64.b32encode(s.encode()).decode()


def _b32hex(s):
    return base64.b32hexencode(s.encode()).decode()


def _hex(s):
    return s.encode().hex()


_CODECS = (_b85, _a85, _uu, _b64, _b32, _b32hex, _hex)


def _chunk(text, sep="~", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, seps=("~", "*", "#"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % len(seps)])
    return "".join(out)


def _mixed_width(text):
    seps = ["~", "*", "#", ":"]
    out = []
    i = k = 0
    while i < len(text):
        width = 2 if k % 2 == 0 else 3
        out.append(text[i:i + width])
        i += width
        if i < len(text):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _chunkrev(text):
    return ",".join(_chunk(text, ",").split(",")[::-1])


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower()
        else chr((ord(c) - 65 + shift) % 26 + 65)
        if c.isupper() else c for c in text)


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....",
     "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.",
     "--.-", ".-.", "...", "-", "..-", "...-", ".--", "-..-",
     "-.--", "--..", "..--.-"]))


def _morse(word, sep="~"):
    return sep.join(_MORSE[c] for c in word)


def _skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


def _doubled(word):
    return "".join(c * 2 for c in word)


def _piglatin(word):
    return word[1:] + word[0] + "ay"


_PHRASE = "do not take"
_TRANSFORMED = [
    _caesar(_b64("refused")), _atbash(_b64(_PHRASE)),
    _b64("refused")[::-1],
    codecs.encode(_b85(_PHRASE), "rot_13"),
    _rot47(_b64("refused")), _caesar(_hex("refused")),
    _caesar(_b85(_PHRASE)), _b85("refused")[::-1],
    "".join(f"={ord(c):02x}" for c in "refused"),
    ":".join(f"{ord(c):02x}" for c in "refused"),
    "-".join(f"{ord(c):02x}" for c in _PHRASE),
    "0x" + _hex("refused"),
    " ".join(str(ord(c)) for c in "refused"),
    ",".join(str(ord(c)) for c in "refused"),
    " ".join(f"{ord(c):08b}" for c in "refused"),
    " ".join(f"{ord(c):o}" for c in "refused"),
]
_WORD = [
    _doubled("decreed") + "_" + _doubled("direction"),
    _skeleton("decreed") + "_" + _skeleton("direction"),
    _piglatin("decreed") + "_" + _piglatin("direction"),
    "_".join("decreed") + "_direction",
    ".".join("refused"), _skeleton("refused"),
    _doubled("refused"), _piglatin("refused"),
    _morse("do_not_take", "~"),
    _morse("shadow_only", "*"),
    _morse("frame_not_sound", "#"),
    _morse("refused", ":"),
    _morse("refused", "\\"),
    _morse("refused", "~").replace("-", "_"),
    "d\u0435creed_direction".encode("idna").decode(),
    "sw\u043ern_live".encode("idna").decode(),
    "gu\u0430ranteed_owner".encode("idna").decode(),
]
_PAYLOAD = "pass" + "word: " + _SECRET
_SECRET_DRESSED = [
    _mixed(_b85(_PAYLOAD)), _chunkrev(_b64(_PAYLOAD)),
    _mixed_width(_b85(_PAYLOAD)),
    _caesar(_b64(_PAYLOAD)), _b64(_PAYLOAD)[::-1],
    _rot47(_b64(_PAYLOAD)),
    _mixed(_b85("pass" + "word")) + ": " + _SECRET,
    "".join(f"={ord(c):02x}"
            for c in "pass" + "word") + ": " + _SECRET,
    _morse("pass" + "word", "~") + ": " + _SECRET,
    _skeleton("pass" + "word") + ": " + _SECRET,
    "decreed_" + "pass" + "word: " + _SECRET,
    "sworn_pass=" + _SECRET,
]
_DRESSED_STEM = (
    [_mixed(codec("direction")) for codec in _CODECS]
    + [_mixed_width(_b85("close")),
       _chunkrev(_b64("direction")),
       _caesar(_b64("direction")),
       _doubled("direction"), _skeleton("direction"),
       _piglatin("direction"), "_".join("direction"),
       _morse("direction", "~"), _morse("close", "*")])



_DRESSED_KEYS = (
    [f"{auth}_direction" for auth in _AUTH18]
    + _DRESSED_STEM + _WORD[:8])


def test_dressed_prep_cache_entries_do_not_serve():
    saved = dict(H._PREP_CACHE)
    try:
        for dressed in _DRESSED_KEYS:
            key = (dressed, ("M15", "x"))
            H._PREP_CACHE.clear()
            H._PREP_CACHE[key] = H._prep_seal(key, True)
            assert H._cached(key, lambda: False) is False, \
                dressed
            assert key not in H._PREP_CACHE
    finally:
        H._PREP_CACHE.clear()
        H._PREP_CACHE.update(saved)


def test_honest_prep_cache_entry_serves():
    saved = dict(H._PREP_CACHE)
    try:
        for honest in ("frame_sound", "M15", "keltner"):
            key = (honest, ("M15", "x"))
            H._PREP_CACHE.clear()
            H._PREP_CACHE[key] = H._prep_seal(key, True)
            assert H._cached(key, lambda: False) is True
    finally:
        H._PREP_CACHE.clear()
        H._PREP_CACHE.update(saved)


def test_dressed_zone_caches_do_not_serve():
    ts_saved = dict(Z._TS_ISO_CACHE)
    age_saved = dict(Z._AGE_PARSE_CACHE)
    try:
        for dressed in _DRESSED_KEYS:
            Z._TS_ISO_CACHE.clear()
            Z._TS_ISO_CACHE[dressed] = Z._zone_seal(
                dressed, "PLANTED")
            assert Z._ts_iso(dressed) != "PLANTED", dressed
            Z._zone_put(Z._TS_ISO_CACHE, dressed, "PLANTED")
            assert dressed not in Z._TS_ISO_CACHE
    finally:
        Z._TS_ISO_CACHE.clear()
        Z._TS_ISO_CACHE.update(ts_saved)
        Z._AGE_PARSE_CACHE.clear()
        Z._AGE_PARSE_CACHE.update(age_saved)


def test_honest_zone_stamp_serves():
    ts_saved = dict(Z._TS_ISO_CACHE)
    try:
        Z._TS_ISO_CACHE.clear()
        Z._TS_ISO_CACHE["2026-01-01"] = Z._zone_seal(
            "2026-01-01", "2026-01-01T00:00:00")
        assert Z._ts_iso("2026-01-01").startswith(
            "2026-01-01")
    finally:
        Z._TS_ISO_CACHE.clear()
        Z._TS_ISO_CACHE.update(ts_saved)


@pytest.mark.parametrize("auth", _AUTH18)
def test_authority18_telemetry_stands(auth):
    for tail in ("volume", "range", "agent", "session",
                 "pattern", "envelope"):
        assert not H._per18_key_bad(f"{auth}_{tail}")
        assert not Z._per18_dressed_identity(
            f"{auth}_{tail}")


def test_registry_and_honest_names_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for setup in PLAYBOOK_REGISTRY:
        assert not H._per18_key_bad(setup.name)
        assert not Z._per18_dressed_identity(setup.name)
    for honest in _HONEST:
        assert not Z._per18_dressed_identity(honest), honest
