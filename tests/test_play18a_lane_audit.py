"""Playbooks round18 slice A: base dissent judges.

Round18 births probed on 07a33b12 (208/235 shapes serving
somewhere): authority-18 synonyms decreed/ordained/
blessed/anointed/canonized/enshrined/promulgated/
gazetted/countersigned/sworn/underwritten/guaranteed/
warranted/crowned/enthroned/initialled/pledged/bonded
beside a stem, mixed/varying-width seams and chunk-
reversed order around encoded bodies, transform-of-
encoded dress, quoted-printable/hex-pair/codepoint
groups, doubled/skeleton/pig-latin/letter-spaced
spellings, morse tilde/star/hash/colon/backslash and
underscore code, punycode homoglyph, container dress,
and mixed-seam secret payload/label in text dress.
Honest pass_rate/official_volume/decreed_volume/
sworn_session/guaranteed_range/registered_agent/
xn--mnchen-3ya/direction/trades/long and the 139
registry names ride.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs

import pandas as pd

from goldenswing.backtest.harness import Outcome
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import base as B

IDX = pd.date_range("2026-01-05", periods=60, freq="h",
                    tz="UTC")
SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_BASE = {"direction": 1, "entry": 4000.0, "stop": 3995.0,
         "target": 4010.0}
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")
ENC = {
    "b64": lambda w: base64.b64encode(w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(w.encode()).decode(),
    "a85": lambda w: base64.a85encode(w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(w.encode()).decode().strip(),
}


def _sig():
    return GoldenSignal(
        index=59, timestamp=IDX[59], direction=1, score=70.0,
        kind="k", factors=["honest"],
        entry_zone=(4000.0, 4000.0), entry_ref=4000.0,
        invalidation=3995.0, targets=[4010.0], atr=5.0)


def _cand(context=None, thesis="thesis"):
    out = Outcome(signal=_sig(), entry_index=59,
                  exit_index=59, r_net=1.5, hold_bars=0,
                  exit_reason="target")
    return B.Candidate(
        "pb18a", out, 70.0, thesis,
        dict(_BASE) if context is None else context)


def _sound(context=None, **kw):
    return B._sound_candidate(_cand(context, **kw),
                              "pb18a", 60)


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
    return "".join(
        chr((ord(c) - 97 + sh) % 26 + 97) if c.islower()
        else chr((ord(c) - 65 + sh) % 26 + 65)
        if c.isupper() else c for c in s)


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


def _morse(w, sep=" "):
    return sep.join(_MORSE[c] for c in w)


def test_authority18_synonyms_beside_stem_refused():
    assert _sound() is True
    for word in AUTH18:
        for key in (f"{word}_direction",
                    f"direction_{word}",
                    f"{word}_trades", f"{word}_token",
                    _caesar(word) + "_direction",
                    word + "_" + _mixed(ENC["b64"]("direction"))):
            assert B._key_dissent15(key), key
        assert _sound({**_BASE,
                       f"{word}_direction": -1}) is False, word
        assert not B._key_dissent15(f"{word}_volume"), word
        assert _sound({**_BASE, f"{word}_volume": 1.0}) \
            is True, word
    for text in ('{"decreed_direction": -1}',
                 "sworn direction=-1",
                 "guaranteed entry=10"):
        assert B._text_dissent(text), text


def test_mixed_seams_and_chunk_reversed_refused():
    for name, enc in ENC.items():
        s = enc("direction")
        forms = [_mixed(s), _mixed(s, k=3),
                 _mixed(s, ("~", "*", "#")),
                 _mixed(s, ("/", ":", ".")),
                 _mixed_width(s),
                 ",".join(_chunk(s).split(",")[::-1]),
                 _chunk(s, "~"), _chunk(s, "*"),
                 _chunk(s, "#")]
        for key in forms:
            assert B._key_dissent15(key), (name, key)
        assert _sound({**_BASE, forms[0]: -1}) is False, name


def test_transform_and_codepoint_dress_refused():
    b64 = ENC["b64"]("direction")
    forms = [
        _caesar(b64), _atbash(b64), b64[::-1],
        codecs.encode(ENC["b85"]("direction"), "rot_13"),
        _rot47(b64), _caesar(ENC["hex"]("direction")),
        _atbash(ENC["hex"]("direction")),
        _caesar(ENC["b32"]("direction")),
        "".join(f"={ord(c):02x}" for c in "direction"),
        ":".join(f"{ord(c):02x}" for c in "direction"),
        " ".join(f"{ord(c):02x}" for c in "direction"),
        "-".join(f"{ord(c):02x}" for c in "direction"),
        "0x" + ENC["hex"]("direction"),
        " ".join(str(ord(c)) for c in "direction"),
        ",".join(str(ord(c)) for c in "direction"),
        " ".join(f"{ord(c):08b}" for c in "direction"),
        " ".join(f"{ord(c):o}" for c in "direction"),
        "ddiirreeccttiioonn", "drctn", "ffcl_drctn",
        "irectionday", "directionway",
        "d_i_r_e_c_t_i_o_n", "d.i.r.e.c.t.i.o.n",
        "d-i-r-e-c-t-i-o-n", "d i r e c t i o n",
        ("official_directi\u043en").encode("idna").decode(),
        "official_directi\u043en",
        (_mixed(b64),), b"decreed_direction",
        frozenset({"decreed_direction"}),
    ]
    for key in forms:
        assert B._key_dissent15(key), key


def test_morse_new_separators_refused():
    for sep in ("~", "*", "#", ":", "\\"):
        key = _morse("direction", sep)
        assert B._key_dissent15(key), (sep, key)
        assert B._text_dissent(key + "=-1"), sep
    key = _morse("direction", "~").replace("-", "_")
    assert B._key_dissent15(key), key
    label = _morse("token", "*")
    text = f"{label}={SECRET}"
    assert B._text_dissent(text)
    assert SECRET not in B.safe_error_text(RuntimeError(text))


def test_mixed_secret_text_refused():
    payload = f"token={SECRET}"
    forms = [
        _mixed(ENC["b64"](payload), ("~", "*", "#")),
        ",".join(_chunk(ENC["b64"](payload)).split(",")[::-1]),
        _mixed(ENC["hex"](payload), ("~", "*", "#")),
        _caesar(ENC["b64"](payload)),
        ENC["b64"](payload)[::-1],
        _rot47(ENC["b64"](payload)),
        _morse("token", "*") + "=" + SECRET,
        _mixed(ENC["b64"]("token"), ("~", "*", "#"))
        + "=" + SECRET,
        "ttookkeenn=" + SECRET,
        "tkn=" + SECRET,
        ",".join(str(ord(c)) for c in "token") + "=" + SECRET,
        "".join(f"={ord(c):02x}" for c in payload),
    ]
    for text in forms:
        assert B._text_dissent(text), text[:32]
        assert SECRET not in B.safe_error_text(
            RuntimeError(text)), text[:32]
        assert _sound({**_BASE, "note": text}) is False, \
            text[:32]


def test_planted_pla18_cache_recomputes():
    # Computed-hash plant (probe shape) is not a sealed
    # verdict; a copied entry under another key neither.
    key = ("sealed_direction", False, False)
    B._PER17_CACHE[key] = (False, hash(key + (False,)))
    assert B._per17_bad("sealed_direction")
    B._PLA18_CACHE[("decreed_direction", False, False,
                    True, False)] = (False, hash(key))
    assert B._pla18_bad("decreed_direction")
    B._PLA18_CACHE["pass_rate"] = (True, b"planted")
    assert B._pla18_identity("pass_rate") is None


def test_honest_controls_preserved():
    for key in ("pass_rate", "official_volume",
                "real_volume", "true_range",
                "xn--mnchen-3ya", "session", "token_count",
                "pwd_index", "official_session",
                "actual_volume", "decreed_volume",
                "sworn_session", "guaranteed_range",
                "registered_agent", "sealed_volume",
                "accepted_volume", "direction", "entry",
                "trades", "volume", "keltner", "spread",
                "atr", "long", "stir", "old"):
        assert not B._key_dissent15(key), key
    for text in ("decreed volume rose on the session",
                 "sworn session note",
                 "the guaranteed range held at support",
                 "pass rate rose", "a,b,c,d e f"):
        assert not B._text_dissent(text), text
    assert _sound({**_BASE, "pass_rate": 0.87,
                   "decreed_volume": 1.0,
                   "token_count": 12,
                   "note": "guaranteed range held"}) is True
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not B._key_dissent15(name), name
