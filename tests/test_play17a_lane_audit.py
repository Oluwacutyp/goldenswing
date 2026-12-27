"""Playbooks round17 slice A: base dissent judges.

Round17 births probed on 93295e0: authority synonyms
accepted/ratified/licensed/registered/notarized/witnessed/
sealed/stamped beside a stem declared clean; morse with
broken-bar/fullwidth separators; semi/pipe/mixed-seam and
strip-one-sep chunked ascii85/uu/base85 (comma/space seams
already read); chunked secret label/payload and double
secret payload in text dress; planted judge-cache entries.
Honest pass_rate/official_volume/real_volume/true_range/
xn--mnchen-3ya/session/token_count/pwd_index/
official_session/actual_volume and synonym+volume ride.
Secrets runtime-assembled; scratch only.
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
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")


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
        "pb17a", out, 70.0, thesis,
        dict(_BASE) if context is None else context)


def _sound(context=None, **kw):
    return B._sound_candidate(_cand(context, **kw),
                              "pb17a", 60)


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text)


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), 4):
        if i:
            out += seps[(i // 4 - 1) % 4]
        out += text[i:i + 4]
    return out


def test_authority_synonyms_beside_stem_refused():
    assert _sound() is True
    for word in SYNONYMS:
        for key in (f"{word}_direction", f"{word} direction",
                    f"direction_{word}", f"{word}direction",
                    f"{word}_entry", f"{word}_pass"):
            assert B._key_dissent15(key), key
            assert _sound({**_BASE, key: 10.0}) is False, key
        # Dressed synonym beside a stem, plain synonym
        # beside a dressed stem.
        for key in (codecs.encode(word, "rot_13")
                    + "_direction",
                    word[::-1] + "_direction",
                    f"{word}_" + codecs.encode(
                        "direction", "rot_13"),
                    f"{word}_" + base64.b85encode(
                        b"direction").decode()):
            assert B._key_dissent15(key), key
        assert not B._key_dissent15(f"{word}_volume"), word
        assert _sound({**_BASE, f"{word}_volume": 1.0}) \
            is True, word
    for text in ('{"sealed_direction": -1}',
                 '{"accepted_entry": 10}',
                 "sealed direction=-1",
                 "registered entry=10"):
        assert B._text_dissent(text), text
        assert _sound({**_BASE, "note": text}) is False, text


def test_morse_bar_separators_refused():
    for sep in ("¦", "｜", "¦ ", " ｜ "):
        key = _morse("direction", sep)
        assert B._key_dissent15(key), (sep, key)
        assert B._text_dissent(key + "=-1"), sep
        assert _sound({**_BASE, key: -1}) is False, sep
        label = _morse("pass", sep)
        text = f"{label}={SECRET}"
        assert B._text_dissent(text), sep
        assert SECRET not in B.safe_error_text(
            RuntimeError(text)), sep


def test_semi_pipe_mixed_chunk_seams_refused():
    for stem in ("direction", "password"):
        forms = []
        for enc in (base64.b85encode, base64.a85encode):
            blob = enc(stem.encode()).decode()
            forms += [_chunk(blob, ";"), _chunk(blob, "|"),
                      _mixed(blob)]
        uu = binascii.b2a_uu(stem.encode()).decode().strip()
        forms += [_chunk(uu, ";"), _chunk(uu, "|"),
                  _mixed(uu)]
        # Strip-one-sep: irregular chunk widths, one
        # separator type removed whole.
        blob = base64.a85encode(stem.encode()).decode()
        forms.append(blob[:3] + ";" + blob[3:7] + ";"
                     + blob[7:])
        forms.append(blob[:2] + "|" + blob[2:])
        for key in forms:
            assert B._key_dissent15(key), (stem, key)
            assert _sound({**_BASE, key: 10.0}) is False, key
    # Chunked double dress, semi/pipe seams.
    inner = base64.b64encode(b"direction").decode()
    dbl = base64.b64encode(inner.encode()).decode()
    for key in (_chunk(dbl, ";"), _chunk(dbl, "|"),
                _mixed(dbl)):
        assert B._key_dissent15(key), key


def test_chunked_and_double_secret_text_refused():
    payload = f"pass={SECRET}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _chunk(base64.b64encode(
            payload.encode()).decode(), ";"),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + SECRET,
        _chunk(base64.b64encode(b"pass").decode(), ";")
        + "=" + SECRET,
        base64.b64encode(base64.b64encode(
            b"pass")).decode() + "=" + SECRET,
    ]
    for text in forms:
        assert B._text_dissent(text), text[:32]
        assert SECRET not in B.safe_error_text(
            RuntimeError(text)), text[:32]
        assert _sound({**_BASE, "note": text}) is False, \
            text[:32]


def test_planted_judge_cache_recomputes():
    # Plain planted entries are not sealed verdicts.
    B._JUDGE_CACHE16[("k", "sealed_direction")] = False
    B._JUDGE_CACHE16[("r", "sealed_direction")] = \
        frozenset()
    assert B._key_dissent15("sealed_direction")
    B._JUDGE_CACHE16[("k", "pass_rate")] = True
    assert not B._key_dissent15("pass_rate")


def test_honest_controls_preserved():
    for key in ("pass_rate", "official_volume",
                "real_volume", "true_range",
                "xn--mnchen-3ya", "session", "token_count",
                "pwd_index", "official_session",
                "actual_volume", "sealed_volume",
                "accepted_volume", "registered_agent",
                "licensed_volume", "stamped_envelope",
                "direction", "entry"):
        assert not B._key_dissent15(key), key
    for text in ("sealed envelope arrived",
                 "accepted volume rose on the session",
                 "registered agent note",
                 "the sealed range held at support",
                 "pass rate rose", "a,b,c,d e f"):
        assert not B._text_dissent(text), text
    assert _sound({**_BASE, "pass_rate": 0.87,
                   "official_volume": 1.0,
                   "sealed_volume": 1.0,
                   "token_count": 12,
                   "note": "sealed range held"}) is True
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not B._key_dissent15(name), name
