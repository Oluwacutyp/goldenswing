"""Playbooks round18 slice C: registry + intelligence.

Authority-18 synonyms declared as second census entries
and read clean in prose; mixed-seam/chunk-reversed/
transform/doubled/skeleton/morse-new-separator identity
and secret dress; punycode homoglyph identity; planted
sealed-cache entries; intelligence redaction leaked
mixed-seam/doubled/skeleton/dec/morse-star secret
labels verbatim.  Honest pins: all 139 registry names
live and clean, decreed_volume/sworn_session/
guaranteed_range/pass_rate/true_range/xn--mnchen-3ya/
official_volume/session/token_count/pwd_index/
official_session/actual_volume stand, synonym+non-twin
names declare.
"""
import base64
import binascii

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.intelligence import playbooks as IP
from goldenswing.playbooks.base import Playbook

VAL = "abcd" + "1234" + "efgh"
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9"}.items()}


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text if c in _MORSE)


def _chunk(s, sep=",", k=2):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


def _mixed(s, seps=(",", ";", "|"), k=2):
    out = []
    for i in range(0, len(s), k):
        out.append(s[i:i + k])
        if i + k < len(s):
            out.append(seps[(i // k) % len(seps)])
    return "".join(out)


def _caesar(s, sh=3):
    return "".join(
        chr((ord(c) - 97 + sh) % 26 + 97) if c.islower()
        else chr((ord(c) - 65 + sh) % 26 + 65)
        if c.isupper() else c for c in s)


def _stub(name, init=None, **attrs):
    body = {
        "name": name, "live": True, "description": "d",
        "context_description": "c", "regime_scope": "both",
        "session_scope": "any", "live_threshold": 0.0,
        "candidates": lambda self, ctx: [],
        "check_live_signal":
            lambda self, s, ctx, context=None: (True, "")}
    if init is not None:
        body["__init__"] = init
    body.update(attrs)
    return type("Stub18c_" + name, (Playbook,), body)


def _refused(name, cls=None, **attrs):
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, cls or _stub(name, **attrs),
                       "H1", R.ROUTE_H1_ROSTER)


def _declares(name, **attrs):
    spec = R.PlaybookSpec(name, _stub(name, **attrs),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == name
    return spec


@pytest.mark.parametrize("word", AUTH18)
def test_authority18_twins_refused(word):
    for text in (f"{word}_qm_m5", f"qm_m5_{word}",
                 f"{word} qm_m5"):
        assert R._phrase_dissent(text), text
        assert not R._clean_text(text, limit=4000), text


def test_authority18_spec_twins_refused():
    for word in ("decreed", "sworn", "guaranteed",
                 "bonded"):
        _refused(f"{word}_qm_m5")
        _refused(f"qm_m5_{word}")
        _refused(f"{word}_hot_scalp")
        _refused(f"{word}qm_m5")
        _refused(f"qm_{word}_m5")
    _refused(f"{_caesar('official')}_{_caesar('qm_m5')}")
    _refused("decreed"[::-1] + "_qm_m5")
    _refused("decreed_" + "qm_m5"[::-1])


def test_mixed_morse_doubled_skeleton_dress_refused():
    b64qm = base64.b64encode(b"qm_m5").decode()
    forms = [
        "official " + _mixed(b64qm, ("~", "*", "#")),
        "official " + ",".join(
            _chunk(b64qm).split(",")[::-1]),
        "official " + _caesar(b64qm),
        _morse("officialqmm5", "~"),
        _morse("officialqmm5", "*"),
        "official qqmm__mm55",
        "ffcl qm_m5",
        ("decreed_directi\u043en").encode("idna").decode(),
        "official_qm_m5".replace("o", "\u043e", 1),
    ]
    for text in forms:
        assert R._phrase_dissent(text), text
        assert not R._clean_text(text, limit=4000), text
    payload = f"token={VAL}"
    for text in (
            _mixed(base64.b64encode(
                payload.encode()).decode(), ("~", "*", "#")),
            ",".join(_chunk(base64.b64encode(
                payload.encode()).decode()).split(",")[::-1]),
            _caesar(base64.b64encode(
                payload.encode()).decode()),
            _morse("token", "*") + "=" + VAL,
            "ttookkeenn=" + VAL,
            "tkn=" + VAL):
        assert R._secret_dressed(text), text[:32]
        assert not R._clean_text(text, limit=4000), text[:32]


def test_planted_sealed_caches_recompute():
    R._CLEAN_TEXT_CACHE[("decreed qm_m5", 4000, None)] = True
    assert not R._clean_text("decreed qm_m5", limit=4000)
    R._DECODED_TEXTS_CACHE["decreed qm_m5"] = ()
    assert R._phrase_dissent("decreed qm_m5")
    R._PLA18_CACHE[("decreed qm_m5", True, False,
                    True, False)] = (False, b"planted")
    assert R._pla18_bad("decreed qm_m5", prose=True)
    R._AUTHORITY_REMAINDERS_CACHE["decreed_qm_m5"] = \
        frozenset({"decreed_qm_m5"})
    _refused("decreed_qm_m5")


def test_intelligence_redaction_round18():
    payload = f"token={VAL}"
    forms = [
        _mixed(base64.b64encode(
            payload.encode()).decode(), ("~", "*", "#")),
        ",".join(_chunk(base64.b64encode(
            payload.encode()).decode()).split(",")[::-1]),
        _mixed(payload.encode().hex(), ("~", "*", "#")),
        _caesar(base64.b64encode(payload.encode()).decode()),
        base64.b64encode(payload.encode()).decode()[::-1],
        _morse("token" + VAL, "~"),
        _morse("token", "*") + "=" + VAL,
        _mixed(base64.b64encode(b"token").decode(),
               ("~", "*", "#")) + "=" + VAL,
        "ttookkeenn=" + VAL,
        "tkn=" + VAL,
        ",".join(str(ord(c)) for c in "token") + "=" + VAL,
        "".join(f"={ord(c):02x}" for c in payload),
        binascii.b2a_uu(payload.encode()).decode().strip(),
    ]
    for form in forms:
        red = IP._redact_text(form)
        assert VAL not in red, form
        assert form not in red, form
    for text in ("pass_rate=0.9", "true_range",
                 "xn--mnchen-3ya", "official_volume",
                 "decreed_volume", "sworn_session",
                 "token_count=12", "official_session"):
        assert IP._redact_text(text) == text, text


def test_honest_controls_stand():
    assert len(R.PLAYBOOK_NAMES) == 139
    for name in R.PLAYBOOK_NAMES:
        assert R.spec_for(name) is not None, name
        assert not R._phrase_dissent(name), name
        assert not R._secret_dressed(name), name
    for text in ("pass_rate=0.9", "true_range",
                 "official_volume", "xn--mnchen-3ya",
                 "decreed_volume", "sworn_session",
                 "guaranteed_range",
                 "decreed volume rose",
                 "registered agent note",
                 "the guaranteed range held",
                 "qm_m5 live on demo",
                 "decreed shape live on demo",
                 "session", "token_count=12",
                 "pwd_index=3", "official_session",
                 "actual_volume",
                 "goldenswing.playbooks.registered_earners"):
        assert R._clean_text(text, limit=4000), text
    _declares("decreed_volume")
    _declares("sworn_session")
    _declares("guaranteed_range_pb18c")
    _declares("play18c_honest_new_shape")
