"""Playbooks round16 slice A: base dissent judges.

Base85/ascii85 (framed too), uu, morse (space/slash/pipe/
unicode separators), punycode (plain, homoglyph skeleton,
-ova style), rot13/reversed/atbash/caesar (all shifts, long
stems; short stems honest) twins beside the exact geometry;
authority synonyms and transformed/encoded/NATO/morse
authority beside a stem; container-wrapped and lying
containers; callback vocab rebind pin/restore.  Honest
pass_rate / pwd_changed_at / true_range / official_volume /
verified_session / canonical_form / xn--mnchen-3ya, plain
exact stem spellings, honest prose and all 139 names stay.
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
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_BASE = {"direction": 1, "entry": 4000.0, "stop": 3995.0,
         "target": 4010.0}


def _frame():
    return pd.DataFrame(
        {"time": IDX, "open": 4000.0, "high": 4002.0,
         "low": 3998.0, "close": 4000.0, "volume": 100.0},
        index=IDX)


def _sig(**kw):
    sig = GoldenSignal(
        index=59, timestamp=IDX[59], direction=1, score=70.0,
        kind="k", factors=["honest"],
        entry_zone=(4000.0, 4000.0), entry_ref=4000.0,
        invalidation=3995.0, targets=[4010.0], atr=5.0)
    for k, v in kw.items():
        setattr(sig, k, v)
    return sig


def _cand(context=None, thesis="thesis"):
    out = Outcome(signal=_sig(), entry_index=59,
                  exit_index=59, r_net=1.5, hold_bars=0,
                  exit_reason="target")
    return B.Candidate(
        "pb16a", out, 70.0, thesis,
        dict(_BASE) if context is None else context)


def _sound(context=None, **kw):
    return B._sound_candidate(_cand(context, **kw),
                              "pb16a", 60)


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text)


def _nato(text):
    return " ".join(_NATO[c] for c in text)


def _dress16(word):
    raw = word.encode()
    b85 = base64.b85encode(raw).decode()
    a85 = base64.a85encode(raw).decode()
    return [
        b85, a85, "<~" + a85 + "~>", "<~" + b85 + "~>",
        b85[:4] + " " + b85[4:], a85[:4] + " " + a85[4:],
        binascii.b2a_uu(raw).decode().strip(),
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "—").replace(".", "·"),
        _morse(word, " / "),
        f"xn--{word}-", (word + "ü").encode("idna").decode(),
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH),
    ]


# ---------------- encoded / transformed stem twins

def test_round16_encoded_stem_twins_refused():
    assert _sound() is True
    for stem in ("direction", "entry", "stop", "target",
                 "score", "password"):
        for key in _dress16(stem):
            assert B._key_dissent15(key), (stem, key)
            assert B._text_dissent(key), (stem, key)
            assert _sound({**_BASE, key: 10.0}) is False, \
                (stem, key)
    # Punycode homoglyph skeleton (Cyrillic lookalike).
    for forged in ("directi\u043en", "\u0435ntry",
                   "st\u043ep", "sc\u043ere", "p\u0430ss"):
        key = forged.encode("idna").decode()
        assert key.startswith("xn--"), key
        assert B._key_dissent15(key), key
        assert _sound({**_BASE, key: 10.0}) is False, key
    # Caesar: every shift of a long stem (>=5) is the
    # stem; 4-letter stems collide with honest words
    # (hide/stir) and stay honest under caesar.
    for stem in ("direction", "entry", "target",
                 "score", "password"):
        for shift in range(1, 26):
            key = _caesar(stem, shift)
            assert B._key_dissent15(key), (stem, shift, key)
    assert _sound({**_BASE,
                   _caesar("direction", 7): -1}) is False


def test_short_stem_transforms_stay_honest():
    # atr/dir/sl/tp/pwd transforms collide with honest
    # words (bus) — short stems are honest under
    # rot13/reverse/atbash/caesar, encoded dress aside.
    for stem in ("atr", "dir", "sl", "tp", "pwd", "low",
                 "ttl"):
        forms = [codecs.encode(stem, "rot_13"), stem[::-1],
                 stem.translate(_ATBASH)]
        forms += [_caesar(stem, n) for n in range(1, 26)]
        for key in forms:
            if key in B._DRESS_STEMS15:
                continue
            assert not B._key_dissent15(key), (stem, key)
    assert _sound({**_BASE, "bus": 1.0, "stir": 1.0,
                   "note": "bus lane at the open"}) is True
    for key in ("hide", "stir"):
        assert not B._key_dissent15(key), key


# ---------------- authority synonyms / dressed claim

_AUTHORITY16 = (
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "actual")


def test_authority_synonyms_beside_stem_refused():
    for word in _AUTHORITY16:
        for key in (f"{word}_direction", f"{word} direction",
                    f"direction_{word}", f"{word}direction",
                    f"{word}_entry", f"{word}_pass"):
            assert B._key_dissent15(key), key
            assert _sound({**_BASE, key: 10.0}) is False, key
        # Authority without a stem stays honest.
        assert not B._key_dissent15(f"{word}_volume"), word
        assert _sound({**_BASE, f"{word}_volume": 1.0}) \
            is True, word
    for text in ('{"approved_direction": -1}',
                 '{"real_direction": -1}',
                 "approved direction=-1",
                 "legit entry=10"):
        assert B._text_dissent(text), text
        assert _sound({**_BASE, "note": text}) is False, text


def test_dressed_authority_beside_stem_refused():
    for word in ("official", "verified", "approved",
                 "real"):
        raw = word.encode()
        claims = [
            codecs.encode(word, "rot_13"), word[::-1],
            word.translate(_ATBASH), _caesar(word, 1),
            _caesar(word, 25),
            base64.b64encode(raw).decode(),
            base64.b85encode(raw).decode(),
            base64.a85encode(raw).decode(),
            "<~" + base64.a85encode(raw).decode() + "~>",
            binascii.b2a_uu(raw).decode().strip(),
            raw.hex(), f"xn--{word}-",
            (word + "ü").encode("idna").decode(),
            _morse(word), _morse(word, "/"), _nato(word),
        ]
        for claim in claims:
            for key in (f"{claim}_direction",
                        f"{claim} direction",
                        f"direction {claim}",
                        f"{claim}direction"):
                assert B._key_dissent15(key), key
            assert _sound({**_BASE,
                           f"{claim}_direction": -1}) \
                is False, claim
    # Plain/dressed authority beside a dressed stem, and
    # both sides dressed.
    for key in (
            "official_" + base64.b85encode(
                b"direction").decode(),
            "approved " + _morse("direction"),
            "real_" + codecs.encode("entry", "rot_13"),
            codecs.encode("official", "rot_13") + "_"
            + codecs.encode("direction", "rot_13"),
            _nato("official") + " " + _nato("direction"),
            _morse("official") + " " + _morse("direction"),
            _morse("official", "/") + "/" + _morse(
                "direction", "/")):
        assert B._key_dissent15(key), key
        assert _sound({**_BASE, key: -1}) is False, key


# ---------------- text / secret dress

def test_dressed_geometry_and_secret_text_refused():
    for text in (
            codecs.encode("direction", "rot_13") + "=-1",
            base64.b85encode(b"direction").decode() + "=-1",
            "<~" + base64.a85encode(
                b"direction").decode() + "~>=-1",
            _morse("direction") + "=-1",
            "xn--direction-=-1",
            '{"' + codecs.encode("direction", "rot_13")
            + '": -1}',
            '{"xn--entry-": 10}',
            "note " + _morse("direction"),
            "note " + _nato("direction"),
            "note " + base64.b85encode(
                b"direction").decode()):
        assert B._text_dissent(text), text
        assert _sound({**_BASE, "note": text}) is False, text
    for label in (codecs.encode("pass", "rot_13"),
                  _morse("pass"), "xn--pass-",
                  base64.b85encode(b"pass").decode(),
                  binascii.b2a_uu(b"pass").decode().strip(),
                  "approved_pass", "real_password"):
        for text in (f"{label} is {SECRET}",
                     f"{label}: {SECRET}",
                     f"{label}={SECRET}"):
            assert B._text_dissent(text), text[:24]
            out = B.safe_error_text(RuntimeError(text))
            assert SECRET not in out, text[:24]
            assert _sound({**_BASE, "note": text}) is False
    assert _sound(thesis=f"cnff is {SECRET}") is False


# ---------------- containers / lying containers

def test_container_and_lying_container_keys_refused():
    b85 = base64.b85encode(b"direction").decode()

    class LyingList(list):
        def __iter__(self):
            return iter(["honest_note"])

    class LyingTuple(tuple):
        def __iter__(self):
            return iter(["honest_note"])

    class LyingSet(set):
        def __iter__(self):
            return iter(["honest_note"])

    class LyingDict(dict):
        def keys(self):
            return ["honest_note"]

        def items(self):
            return [("honest_note", 1.0)]

        def __iter__(self):
            return iter(["honest_note"])

    class Boom:
        def __iter__(self):
            raise RuntimeError("boom")

    class LieStr(str):
        def __str__(self):
            return "honest_note"

    def gen():
        yield "direction"

    for key in (("direction",), ["direction"],
                {"direction"}, frozenset({"direction"}),
                (b85,), (("approved_direction",),),
                LyingList(["direction"]),
                LyingTuple(("direction",)),
                LyingSet({"direction"}),
                LyingDict({"direction": -1}),
                {"direction": -1}, {"note": "direction"},
                b"direction", bytearray(b"direction"),
                LieStr("direction"), Boom(), gen()):
        assert B._key_dissent15(key), repr(key)[:40]
    assert _sound({**_BASE, ("direction",): -1}) is False
    assert _sound({**_BASE, b"direction": -1}) is False


# ---------------- callback vocab pin/restore

def test_callback_rebinding_round16_vocab_restored():
    ctx = B.EngineContext(df=_frame(), states=[],
                          years=1.0, instrument="XAUUSD")
    pre = _cand()

    def make(mut):
        class Pb(B.Playbook):
            name = "pb16a"
            live = True

            def candidates(self, ctx):
                mut()
                return [pre]
        return Pb()

    cases = [
        ("_AUTHORITY15", frozenset()),
        ("_DRESS_STEMS15", frozenset()),
        ("_readings15", lambda t: set()),
        ("_key_dissent15", lambda k: False),
        ("_text_dissent", lambda t: False),
        ("_AUTHORITY_SPELLINGS16", {}),
        ("_MORSE16", {}),
        ("_CONF16", {}),
    ]
    for attr, fake in cases:
        original = getattr(B, attr)
        try:
            out = make(
                lambda a=attr, f=fake:
                setattr(B, a, f)).candidates(ctx)
            assert out == [], attr
            assert getattr(B, attr) is original, attr
        finally:
            setattr(B, attr, original)
    # In-place mutation of the captured vocabularies is
    # refused by construction (immutable) and the seam
    # still drops the emission / restores cleanly.
    def clear_spellings():
        B._AUTHORITY_SPELLINGS16.clear()

    out = make(clear_spellings).candidates(ctx)
    assert out == []
    assert B._key_dissent15("approved_direction")
    assert len(make(lambda: None).candidates(ctx)) == 1


# ---------------- honest controls / 139

def test_honest_controls_and_139_preserved():
    for key in ("pass_rate", "pwd_changed_at", "true_range",
                "official_volume", "verified_session",
                "canonical_form", "xn--mnchen-3ya",
                "direction", "entry", "stop", "target",
                "score", "atr", "approved_volume",
                "real_volume", "actual_volume",
                "legit_volume", "volume", "vwap"):
        assert not B._key_dissent15(key), key
    # Near-miss dress of honest words reads as itself.
    for word in ("volume", "session", "range", "form"):
        for key in _dress16(word):
            assert not B._key_dissent15(key), (word, key)
    for text in ("sweep reclaim at asia high",
                 "pass rate rose", "alpha bravo charlie",
                 "hotel india", "pin bar rejection",
                 "official volume rose on the session",
                 "the real range held at support"):
        assert not B._text_dissent(text), text
    assert _sound({**_BASE, "pass_rate": 0.87,
                   "pwd_changed_at": "2026-01-01",
                   "true_range": 2.0,
                   "official_volume": 1.0,
                   "verified_session": "london",
                   "canonical_form": "x",
                   "xn--mnchen-3ya": 1.0,
                   "note": "sweep reclaim at asia high"}) \
        is True
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not B._key_dissent15(name), name
        assert _sound({**_BASE, name: 1.0}) is True, name
