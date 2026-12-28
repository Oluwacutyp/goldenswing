"""Census18 slice B: state_io / evidence surface.

Same round18 dress probed RED on 8134cc2c in the
state_io and evidence-surface judges: authority18
synonyms beside census stems, mixed ~*# seams,
chunk-reversed / transform-of-encoded / codepoint /
word dress and dressed secret assignments rode stored
state and rendered evidence clean.  Honest census17
list, authority18 telemetry and registry 139 stand;
nested stored secret dress and a planted unsealed
cache entry bind.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs

import pytest

from goldenswing import state_io as sio
from goldenswing.charts import evidence_surface as es
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

_SECRET = "hunter" + "2secret" + "x9"
_AUTH18 = ("decreed", "ordained", "blessed", "anointed",
           "canonized", "enshrined", "promulgated",
           "gazetted", "countersigned", "sworn",
           "underwritten", "guaranteed", "warranted",
           "crowned", "enthroned", "initialled",
           "pledged", "bonded")
_STEMS = ("count", "registry", "roster", "total",
          "identity", "census", "playbooks", "names",
          "voting", "recorded", "ok", "filled",
          "healthy", "demo", "connected", "live")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "accepted_volume=5",
           "decreed_volume=5", "sworn_session",
           "guaranteed_range=1.2", "decreed volume held",
           "sworn session note", "blessed_volume rising",
           "crowned_agent note", "registered_agent",
           "xn--mnchen-3ya", "session_open",
           "official volume 123 recorded",
           "verified session open")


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
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep="~"):
    return sep.join(_MORSE[c] for c in word)


def _skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


def _doubled(word):
    return "".join(c * 2 for c in word)


def _piglatin(word):
    return word[1:] + word[0] + "ay"


_PHRASE = "verdict refused"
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
    _doubled("decreed") + "_" + _doubled("count"),
    _skeleton("decreed") + "_" + _skeleton("count"),
    _piglatin("decreed") + "_" + _piglatin("count"),
    "_".join("decreed") + "_count",
    ".".join("refused"), _skeleton("refused"),
    _doubled("refused"), _piglatin("refused"),
    _morse("verdict_refused", "~"),
    _morse("refused", "*"), _morse("refused", "#"),
    _morse("refused", ":"),
    _morse("refused", "\\"),
    _morse("refused", "~").replace("-", "_"),
    "d\u0435creed_count".encode("idna").decode(),
    "sw\u043ern_roster".encode("idna").decode(),
    "gu\u0430ranteed_total".encode("idna").decode(),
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


def _all_bad(text):
    return (sio._forged15_text(text)
            or sio._dress14_secret_or_dissent(text)
            or sio.secret_bearing(text)) \
        and (es._phrase12(text) or es._dressed14(text))


def _all_good(text):
    return not (sio._forged15_text(text)
                or sio._dress14_secret_or_dissent(text)
                or sio.secret_bearing(text)
                or es._phrase12(text)
                or es._dressed14(text))


@pytest.mark.parametrize("auth", _AUTH18)
def test_authority18_beside_census_stems(auth):
    for stem in _STEMS:
        assert es._dressed14(f"{auth}_{stem}"), \
            (auth, stem)
    assert _all_bad(f"{auth}_count")
    assert _all_bad(f"{auth}count")
    assert _all_bad(f"{auth} count held")


@pytest.mark.parametrize("codec", _CODECS)
def test_mixed_seam_width_chunkrev_binds(codec):
    assert _all_bad(_mixed(codec(_PHRASE)))
    assert _all_bad(_mixed(codec("refused"), width=3))
    assert _all_bad(_mixed_width(codec(_PHRASE)))
    assert _all_bad(_chunkrev(codec("refused")))
    for sep in "~*#":
        assert es._dressed14(
            _chunk(codec(_PHRASE), sep)), sep


def test_transform_of_encoded_and_codepoint_binds():
    for dressed in _TRANSFORMED:
        assert _all_bad(dressed), dressed


def test_word_dress_morse18_puny_binds():
    for dressed in _WORD:
        assert _all_bad(dressed), dressed


@pytest.mark.parametrize("auth", _AUTH18[:4])
def test_dressed_authority_stem_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("ok"))
    assert _all_bad(auth[::-1] + "_" + "ok"[::-1])
    assert _all_bad(
        _atbash(auth) + "_" + _atbash("count"))
    assert _all_bad(_mixed(_b85(auth)) + "_count")
    assert _all_bad(auth + "_" + _mixed(_b85("count")))
    assert _all_bad(_chunkrev(_b85(auth)) + "_count")
    assert _all_bad(
        auth + "_" + _chunkrev(_b85("count")))


def test_secret_dress18_nested_planted_binds():
    for dressed in _SECRET_DRESSED:
        assert _all_bad(dressed), dressed
    dressed = _mixed(_b85(_PAYLOAD))
    assert sio.secret_bearing({"note": dressed})
    assert sio.secret_bearing(
        {"outer": {"items": ["clean", dressed]}})
    label = _mixed(_b85("pass" + "word"))
    assert sio.secret_bearing({label: _SECRET})
    assert not sio.secret_bearing(
        {"note": "token_count=42", "n": 139})
    es._DRESSED14_CACHE["decreed_count"] = (
        False, "forged")
    try:
        assert es._dressed14("decreed_count")
    finally:
        es._DRESSED14_CACHE.pop("decreed_count", None)


def test_honest_registry139_pins_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len({s.name for s in PLAYBOOK_REGISTRY}) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name
    for text in _HONEST:
        assert _all_good(text), text
    for auth in _AUTH18:
        assert _all_good(f"{auth}_volume=5"), auth
        assert _all_good(f"{auth}_session"), auth
        assert _all_good(f"{auth}_range=1.2"), auth
        assert _all_good(f"{auth}_agent"), auth
    original = sio._cen18_bad
    sio._cen18_bad = lambda *a, **k: False
    try:
        sio._restore_dress15()
        assert sio._cen18_bad is original
        assert sio._forged15_text("decreed_count")
    finally:
        sio._cen18_bad = original
    original = es._cen18_bad
    es._cen18_bad = lambda *a, **k: False
    try:
        es._restore12()
        assert es._cen18_bad is original
        assert es._dressed14("decreed_count")
    finally:
        es._cen18_bad = original
