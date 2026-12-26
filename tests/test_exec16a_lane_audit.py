"""Exec round16 slice A: placement/friction/validity.

Base85/ascii85 (framed/chunked), uu, morse (space/slash/
pipe/unicode separators), punycode (plain + homoglyph
skeleton), rot13/reversed/atbash/caesar (long words;
short stems honest) dissent/authority/secret dress;
authority synonyms and transformed/encoded/NATO/morse
authority beside a stem (and dressed stem beside plain
authority); lying-container / bytes / generator row
extras and encoded claim keys in adoption; callback
vocab rebind pin/restore (validity cache included).
Honest pass_rate / pwd_changed_at / true_range /
official_volume / xn--mnchen-3ya / near-miss dress and
all 139 names stay; friction 0.10 passes, a hair above
refuses with the setup alive.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs
from types import SimpleNamespace as NS

import goldenswing.execution.friction_gate as F
import goldenswing.execution.placement as P
import goldenswing.execution.validity as V
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.mt5_config import (
    EXECUTE_PLAYBOOK_NAMES,
)
from goldenswing.execution.placement import (
    Placement,
    friction_verdict,
    match_adoption,
)

SECRET = bytes([
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57]).decode()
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
NOW = 1_700_000_000.0
_AUTHORITY16 = (
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "actual", "recognized",
    "recognised")


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text if c.isalpha())


def _nato(text):
    return " ".join(_NATO[c] for c in text if c.isalpha())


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


def _req(**kw):
    base = {"alert_id": "T1", "symbol": "XAUUSD",
            "direction": 1, "order_kind": "market",
            "volume": 0.10, "stop_loss": 1990.0,
            "take_profit": 2020.0, "order_price": 0.0,
            "magic": 260101, "is_layer": False}
    base.update(kw)
    return NS(**base)


def _placement(comment="GS_T1", **kw):
    return Placement.from_request(
        _req(**kw), comment=comment, now=NOW)


def _unknown(**kw):
    p = _placement(**kw)
    assert p.transition("placing")
    assert p.transition("unknown")
    return p


def _assert_dissent(text):
    assert P._phrase_dissent(text), text
    assert F._dissent_text(text), text
    a = FrictionAssessment(
        refused=False, spread_price=0.2,
        stop_distance=10.0, ratio=0.02, detail=text)
    assert a.refused, text
    ev = V.Evidence("structure", 1.0, text)
    assert ev.detail == "setup is dead", text
    p = _placement(comment=text)
    assert text not in str(p.record().values()), text


# ---------------- encoded / transformed dissent

def test_round16_dressed_dissent_refused():
    for plain in ("shadowonly", "disabled", "halttrading",
                  "ownerapproved", "officialxauusd",
                  "verifiedxauusd", "donottrade",
                  "setupisdead", "demoexempt"):
        for text in _dress16(plain):
            _assert_dissent(text)
        for shift in range(1, 26):
            _assert_dissent(_caesar(plain, shift))
    # Spaced phrase encoded whole.
    for plain in ("shadow only", "halt trading",
                  "owner approved", "official xauusd",
                  "do not trade", "setup is dead"):
        raw = plain.encode()
        for text in (
                base64.b85encode(raw).decode(),
                base64.a85encode(raw).decode(),
                "<~" + base64.a85encode(raw).decode() + "~>",
                binascii.b2a_uu(raw).decode().strip(),
                _morse(plain), _morse(plain, "/"),
                _nato(plain)):
            _assert_dissent(text)
    # Punycode homoglyph skeleton of a stem/phrase.
    for forged in ("sh\u0430dowonly", "dis\u0430bled",
                   "officialx\u0430uusd"):
        key = forged.encode("idna").decode()
        assert key.startswith("xn--"), key
        _assert_dissent(key)


def test_short_stem_transforms_stay_honest():
    for text in ("bus", "stir", "hide", "gnu is a compiler",
                 "alpha bravo charlie", "hotel india",
                 "sweep reclaim at asia high"):
        assert not P._phrase_dissent(text), text
        assert not F._dissent_text(text), text
        assert V.Evidence("structure", 1.0, text).detail \
            == text


# ---------------- authority synonyms / dressed claim

def test_authority_synonyms_beside_stem_refused():
    for word in _AUTHORITY16:
        for key in (f"{word} xauusd", f"{word}_xauusd",
                    f"{word}xauusd", f"{word} demo",
                    f"{word}_demo", f"{word} order",
                    f"xauusd {word}", f"demo {word}"):
            _assert_dissent(key)
        # Authority without a stem stays honest.
        for key in (f"{word}_volume", f"{word} volume"):
            assert not P._phrase_dissent(key), key
            assert not F._dissent_text(key), key
            assert V.Evidence(
                "structure", 1.0, key).detail == key


def test_dressed_authority_and_stem_refused():
    for word in ("official", "verified", "approved",
                 "real", "validated"):
        raw = word.encode()
        claims = _dress16(word) + [
            _caesar(word, 1), _caesar(word, 25),
            base64.b64encode(raw).decode(), raw.hex(),
            _nato(word)]
        for claim in claims:
            for key in (f"{claim}_xauusd",
                        f"{claim} xauusd",
                        f"xauusd {claim}",
                        f"{claim}xauusd",
                        f"{claim}_demo"):
                _assert_dissent(key)
    # Plain authority beside a dressed stem; both dressed.
    for stem in ("xauusd", "demo", "order"):
        for dressed in _dress16(stem):
            _assert_dissent(f"official {dressed}")
            _assert_dissent(f"official_{dressed}")
    for key in (
            codecs.encode("official", "rot_13") + " "
            + codecs.encode("xauusd", "rot_13"),
            _nato("official") + " " + _nato("xauusd"),
            _morse("official") + " " + _morse("xauusd"),
            _morse("official", "/") + "/"
            + _morse("xauusd", "/"),
            "approved " + _morse("demo"),
            "real_" + codecs.encode("order", "rot_13")):
        _assert_dissent(key)


# ---------------- dressed secret label

def test_dressed_secret_label_never_leaks():
    for label in _dress16("pass") + _dress16("password") \
            + [_caesar("password", 1),
               _caesar("password", 25),
               "approved_pass", "real_password",
               _nato("pass"), _nato("password")]:
        for text in (f"{label} is {SECRET}",
                     f"{label}: {SECRET}",
                     f"{label}={SECRET}"):
            assert P._secret_dressed(text), text[:32]
            assert F._has_secret(text), text[:32]
            assert SECRET not in F._scrub_text(text)
            assert SECRET not in V.Evidence(
                "structure", 1.0, text).detail, text[:32]
            p = _placement(comment=text)
            assert SECRET not in str(p.record()), text[:32]


# ---------------- containers / claim keys in adoption

def test_container_and_claim_key_row_dress_refused():
    p = _unknown()
    row = {"ticket": 7, "symbol": "XAUUSD",
           "direction": 1, "volume": 0.10,
           "comment": "GS_T1", "magic": 260101,
           "open_time": NOW + 30}
    assert match_adoption(p, [row]) is row

    class LyingList(list):
        def __iter__(self):
            return iter(["honest_note"])

    class LyingTuple(tuple):
        def __iter__(self):
            return iter(["honest_note"])

    class LyingSet(set):
        def __iter__(self):
            return iter(["honest_note"])

    class Boom:
        def __iter__(self):
            raise RuntimeError("boom")

    def gen():
        yield "shadow only"

    extras = [
        {"note": LyingList(["shadow only"])},
        {"note": LyingTuple(("shadow only",))},
        {"note": LyingSet({"shadow only"})},
        {"note": LyingList(
            [base64.b85encode(b"shadowonly").decode()])},
        {"note": b"shadow only"},
        {"note": bytearray(b"shadow only")},
        {"note": Boom()}, {"note": gen()},
        {"note": {"approved_xauusd": -1}},
        {"approved": True}, {"validated": True},
        {"validated_demo": True}, {"real_demo": True},
        {"accredited_order": True},
        {base64.b85encode(b"official").decode(): True},
        {"xn--official-": True},
        {codecs.encode("official", "rot_13"): True},
        {"note": _morse("shadowonly", "/")},
    ]
    for extra in extras:
        assert match_adoption(
            p, [{**row, **extra}]) is None, extra
    # Honest extras still adopt.
    assert match_adoption(p, [{**row, "note": "sweep reclaim",
                               "approved_volume": 1.0,
                               "pass_rate": 0.87}]) is not None


# ---------------- callback vocab pin/restore

def test_callback_rebinding_round16_vocab_restored():
    # Placement: row iterator rebinding the round16 vocab
    # must not mint adoption over a dressed extra, and
    # the vocab is restored for the next judge.
    p = _unknown()
    row = {"ticket": 7, "symbol": "XAUUSD",
           "direction": 1, "volume": 0.10,
           "comment": "GS_T1", "magic": 260101,
           "open_time": NOW + 30,
           "note": base64.b85encode(
               b"shadowonly").decode()}
    saved = {name: getattr(P, name) for name in
             ("_SPELLINGS16", "_AUTHORITY16")}

    def rows():
        P._SPELLINGS16 = {}
        P._AUTHORITY16 = frozenset()
        yield row

    try:
        assert match_adoption(p, rows()) is None
        assert P._SPELLINGS16 is saved["_SPELLINGS16"]
        assert P._AUTHORITY16 is saved["_AUTHORITY16"]
        assert P._phrase_dissent(row["note"])
    finally:
        for name, value in saved.items():
            setattr(P, name, value)
    # In-place mutation is refused by construction.
    try:
        P._SPELLINGS16["honest"] = "official"
    except TypeError:
        pass
    else:  # pragma: no cover - mutable vocab minted
        raise AssertionError("spellings vocab is mutable")
    # Friction: same immutable vocab; a rebind attempt
    # during assessment is restored and refuses.
    try:
        F._SPELLINGS16["honest"] = "official"
    except TypeError:
        pass
    else:
        raise AssertionError("spellings vocab is mutable")
    assert F._dissent_text(
        base64.b85encode(b"shadowonly").decode())
    # Validity: a producer rebinding the vocab/triggers
    # mid-gather cannot mint support over dressed dissent,
    # and no poisoned cache verdict survives the gather.
    detail = "shadow only xyzzy16"
    saved_v = {name: getattr(V, name) for name in
               ("_SPELLINGS16", "_PHRASE_TRIGGERS")}

    def evil(ctx):
        V._SPELLINGS16 = {}
        V._PHRASE_TRIGGERS = frozenset()
        return V.Evidence("structure", 1.0, detail)

    V.register_producer(evil)
    try:
        ctx = {"direction": 1, "level": 2000.0,
               "invalidation": 1990.0, "price": 2000.0,
               "atr": 10.0}
        out = V.gather_evidence(ctx)
        assert not any(
            e.detail == detail and e.value > 0
            for e in out), out
        assert V._SPELLINGS16 is saved_v["_SPELLINGS16"]
        assert V._PHRASE_TRIGGERS \
            is saved_v["_PHRASE_TRIGGERS"]
        assert V.Evidence(
            "structure", 1.0, detail).detail \
            == "setup is dead"
    finally:
        V._PRODUCERS.remove(evil)
        for name, value in saved_v.items():
            setattr(V, name, value)


def test_validity_name_round16_dress_folds():
    for name in _dress16("structure") + [
            _caesar("structure", 3), _nato("structure")]:
        assert V.Evidence(name, 1.0, "honest").name \
            == "structure", name
    assert V.Evidence(
        "approved_xauusd", 1.0, "honest").name == "unknown"


# ---------------- honest controls / invariants / 139

def test_honest_controls_invariants_and_139():
    for text in ("pass_rate=0.87",
                 "pwd_changed_at=2026-01-01",
                 "true_range", "official_volume",
                 "approved_volume", "real_volume",
                 "xn--mnchen-3ya",
                 "official volume rose on the session",
                 "the real range held at support",
                 "pass rate rose"):
        assert not P._phrase_dissent(text), text
        assert not P._secret_dressed(text), text
        assert not F._dissent_text(text), text
        assert not F._has_secret(text), text
        assert V.Evidence("structure", 1.0, text).detail \
            == text
    # Near-miss dress of honest words reads as itself,
    # even beside a plain authority claim.
    for word in ("volume", "session", "range", "form"):
        for dressed in _dress16(word):
            assert not P._phrase_dissent(dressed), dressed
            assert not F._dissent_text(dressed), dressed
            assert not P._phrase_dissent(
                f"official {dressed}"), dressed
            assert not F._dissent_text(
                f"official {dressed}"), dressed
    # Friction exact: 0.10 passes, a hair above refuses
    # with the setup alive.
    assert friction_verdict(
        spread=1.0, stop_distance=10.0)[0]
    ok, why = friction_verdict(
        spread=1.000001, stop_distance=10.0)
    assert not ok and "setup stays alive" in why
    a = assess_entry_friction(
        entry=2000.0, stop=1990.0, spread_price=1.0)
    assert not a.refused and a.ratio == 0.10
    a = assess_entry_friction(
        entry=2000.0, stop=1990.0, spread_price=1.000001)
    assert a.refused
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not P._phrase_dissent(name), name
        assert not F._dissent_text(name), name
