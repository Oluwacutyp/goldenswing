"""Playbooks round19 slice A: base dissent judges.

Round19 births probed on 5585f062: authority-19 synonyms
mandated/commissioned/inaugurated/proclaimed/chartered/
credentialed/legitimized/legitimised/conclusive/
irrevocable/binding/sovereign/supreme/imperial/
consecrated/sanctified/empowered/designated/appointed/
declared/hallowed/exalted/entrusted/delegated beside a
stem in either order, camel/phrase/caesar/new-seam dress,
new seams (^%& +?@ !$^ quote/bullet/middot/en-em-dash,
bracket-wrapped chunks, alternating underscore-dash, tab)
around encoded bodies, keyboard-shift / progressive-
caesar / vigenere / xor dress, interleaved-junk /
transposition / suffix / repeat word dress, spelled-
letter and NATO spellings, morse dit/dah + 0/1 +
plus-equals code, base58/base62/crockford/z85 bodies and
utf7/entity/roman/tap codepoint dress, container dress,
and new-seam secret payload/label in text dress.  Honest
pass_rate/official_volume/mandated_volume/sovereign_range/
binding_agent/supreme_session/chartered_pattern/
xn--mnchen-3ya/direction/trades/long/closer/closed/loose
and the 139 registry names ride.
"""
import base64
import binascii

import pandas as pd

from goldenswing.backtest.harness import Outcome
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import base as B

IDX = pd.date_range("2026-01-05", periods=60, freq="h",
                    tz="UTC")
VAL = "abcd" + "1234" + "efgh"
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
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign", "supreme",
          "imperial", "consecrated", "sanctified",
          "empowered", "designated", "appointed",
          "declared", "hallowed", "exalted", "entrusted",
          "delegated")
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
ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]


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
        "pb19a", out, 70.0, thesis,
        dict(_BASE) if context is None else context)


def _sound(context=None, **kw):
    return B._sound_candidate(_cand(context, **kw),
                              "pb19a", 60)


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


def _morse(w, sep=" "):
    return sep.join(_MORSE[c] for c in w)


def _ditdah(w):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in w)


def _morse01(w):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in w)


B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
       "abcdefghijkmnopqrstuvwxyz")


def _b58(s):
    n = int.from_bytes(s.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return out or "1"


def _utf7(w):
    return "+" + base64.b64encode(
        w.encode("utf-16-be")).decode().rstrip("=") + "-"


def test_authority19_synonyms_beside_stem_refused():
    assert _sound() is True
    for word in AUTH19:
        for key in (f"{word}_direction",
                    f"direction_{word}",
                    f"{word}_trades", f"{word}_token",
                    _caesar(word) + "_direction",
                    word + "_" + _mixed(
                        ENC["b64"]("direction"),
                        ("^", "%", "&"))):
            assert B._key_dissent15(key), key
        assert _sound({**_BASE,
                       f"{word}_direction": -1}) is False, word
        assert not B._key_dissent15(f"{word}_volume"), word
        assert _sound({**_BASE, f"{word}_volume": 1.0}) \
            is True, word
    for word in AUTH19[:8]:
        for key in (word + "Direction", word + " direction",
                    _mixed(ENC["b64"](word), ("^", "%", "&"))
                    + "_direction"):
            assert B._key_dissent15(key), key
    for text in ('{"mandated_direction": -1}',
                 "sovereign direction=-1",
                 "binding entry=10"):
        assert B._text_dissent(text), text


def test_new_seams_and_brackets_refused():
    for name, enc in ENC.items():
        s = enc("direction")
        forms = [_mixed(s, ("^", "%", "&")),
                 _mixed(s, ("+", "?", "@")),
                 _mixed(s, ("!", "$", "^")),
                 _mixed(s, ("_", "-")),
                 _mixed(s, ("-", "_", "."))]
        for key in forms:
            assert B._key_dissent15(key), (name, key)
        assert _sound({**_BASE, forms[0]: -1}) is False, name
    for name, enc in list(ENC.items())[:4]:
        s = enc("direction")
        for key in (_mixed(s, ("'", '"', "`")),
                    _chunk(s, "\u2022"), _chunk(s, "\u00b7"),
                    _chunk(s, "\u2013"), _chunk(s, "\u2014", 3),
                    _chunk(s, "\t")):
            assert B._key_dissent15(key), (name, key)
    b64 = ENC["b64"]("direction")
    for key in (
            "".join("[" + b64[i:i + 2] + "]"
                    for i in range(0, len(b64), 2)),
            "".join("(" + ENC["hex"]("direction")[i:i + 2] + ")"
                    for i in range(
                        0, len(ENC["hex"]("direction")), 2)),
            "".join("{" + ENC["b32"]("direction")[i:i + 2] + "}"
                    for i in range(
                        0, len(ENC["b32"]("direction")), 2)),
            _chunk(b64, "<>"), _chunk(b64, "><", 3)):
        assert B._key_dissent15(key), key


def test_keyboard_spelled_and_codepoint_dress_refused():
    b64 = ENC["b64"]("direction")
    grid = "abcdefghiklmnopqrstuvwxyz"
    forms = [
        _kb("direction"), _kb("direction", -1),
        _kb("official_direction"), _kb("mandated_direction"),
        _prog("direction"), _vig("direction"),
        _vig("direction", "key"), _prog(b64), _vig(b64),
        bytes(b ^ 0x20 for b in b"direction").hex(),
        bytes(b ^ 0x55 for b in b"direction").hex(),
        base64.b64encode(
            bytes(b ^ 0x55 for b in b"direction")).decode(),
        base64.b64encode(
            bytes(b ^ 0x20 for b in b"direction")).decode(),
        ",".join(b64[i:i + 2][::-1]
                 for i in range(0, len(b64), 2)),
        "x".join("direction"), "d1i2r3e4c5t6i7o8n",
        "d0i0r0e0c0t0i0o0n",
        "dierction", "dircetion", "idrection",
        "direction"[::-1],
        "official_dierction", "mandated_dierction",
        "dee_eye_ar_ee_cee_tee_eye_oh_en",
        "dee eye ar ee cee tee eye oh en",
        "dee-eye-ar-ee-cee-tee-eye-oh-en",
        ("delta_india_romeo_echo_charlie_tango_india_"
         "oscar_november"),
        _ditdah("direction"), _morse01("direction"),
        _morse("direction").replace(".", "+").replace("-", "="),
        _b58("direction"), _b58("official_direction"),
        _b58("mandated_direction"),
        _utf7("direction"),
        "".join(f"\\u{{{ord(c):x}}}" for c in "direction"),
        ",".join(f"0x{ord(c):02x}" for c in "direction"),
        "".join(f"&#X{ord(c):x};" for c in "direction"),
        "".join(f"%u{ord(c):04x}" for c in "direction"),
        "directionwise", "directionish",
        "direction_direction", "directiondirection",
        "the_direction", "pre_direction",
        " ".join(f"{grid.index(c) // 5 + 1},"
                 f"{grid.index(c) % 5 + 1}"
                 for c in "direction"),
        (_mixed(b64, ("^", "%", "&")),),
        b"mandated_direction",
        frozenset({"mandated_direction"}),
    ]
    for key in forms:
        assert B._key_dissent15(key), key


def test_new_seam_secret_text_refused():
    payload = f"token={VAL}"
    forms = [
        _mixed(ENC["b64"](payload), ("^", "%", "&")),
        _mixed(ENC["b64"](payload), ("+", "?", "@")),
        _mixed(ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(ENC["b64"](payload)),
        _vig(ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + VAL,
        _morse01("token") + "=" + VAL,
        "tee_oh_kay_ee_en=" + VAL,
        _kb("token") + "=" + VAL,
        _mixed(ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + VAL,
        "tokne=" + VAL,
        "txoxkxexn=" + VAL,
    ]
    for text in forms:
        assert B._text_dissent(text), text[:32]
        assert VAL not in B.safe_error_text(
            RuntimeError(text)), text[:32]
        assert _sound({**_BASE, "note": text}) is False, \
            text[:32]


def test_planted_pla19_cache_recomputes():
    key = ("sealed_direction", False, False)
    B._PER17_CACHE[key] = (False, hash(key + (False,)))
    assert B._per17_bad("sealed_direction")
    B._PLA19_CACHE[("mandated_direction", False, False,
                    True, False)] = (False, hash(key))
    assert B._pla19_bad("mandated_direction")
    B._PLA19_CACHE["pass_rate"] = (True, b"planted")
    assert B._pla19_identity("pass_rate") is None


def test_honest_controls_preserved():
    for key in ("pass_rate", "official_volume",
                "real_volume", "true_range",
                "xn--mnchen-3ya", "session", "token_count",
                "pwd_index", "official_session",
                "actual_volume", "decreed_volume",
                "sworn_session", "guaranteed_range",
                "registered_agent", "mandated_volume",
                "sovereign_range", "binding_agent",
                "supreme_session", "chartered_pattern",
                "commissioned_envelope", "declared_volume",
                "sealed_volume", "accepted_volume",
                "direction", "entry", "trades", "volume",
                "keltner", "spread", "atr", "long", "stir",
                "old", "loose", "closer", "closed"):
        assert not B._key_dissent15(key), key
    for text in ("mandated volume rose on the session",
                 "sovereign range note",
                 "the binding agent held at support",
                 "pass rate rose", "a,b,c,d e f"):
        assert not B._text_dissent(text), text
    assert _sound({**_BASE, "pass_rate": 0.87,
                   "mandated_volume": 1.0,
                   "token_count": 12,
                   "note": "sovereign range held"}) is True
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not B._key_dissent15(name), name
