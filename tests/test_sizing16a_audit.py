"""Sizing round16 slice A: uu/morse/punycode births,
authority synonyms, transformed authority, callback
pin/restore.

Shared judges already decode base85/ascii85, punycode
homoglyphs and rot13; the organ-local non-consumption
was uu, morse (space/slash/pipe/unicode), punycode
plain/-ova, reversed/atbash/caesar stems, the round16
authority synonyms (approved/validated/attested/
endorsed/sanctioned/legitimate/legit/officially/
authorised/authorized) and transformed/encoded/NATO/
morse authority beside sizing stems, encoded secret
labels with =/:/space, and property/descriptor getters
rebinding the judges/vocab or poisoning the variant
caches so the same and every later verdict minted a
size.  Honest pass_rate / pwd_index / pwd_changed_at /
official_volume / real_volume / true_range /
xn--mnchen-3ya / margin_used / token_count and all
registry names serve.
"""

import base64
import binascii
import codecs
from types import SimpleNamespace

from goldenswing.live import min_lot as ML
from goldenswing.live import sizing as SZ
from goldenswing.live.min_lot import (
    describe_min_lot,
    evaluate_min_lot,
)
from goldenswing.live.sizing import kelly_fraction, size_for_risk

SECRET = "".join(  # noqa: FLY002 - runtime-assembled
    ["Zx9", "Qw8", "Er7", "Ty6", "Ui5", "Op4"])
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_NATO = {
    "a": "alpha", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_SYNONYMS16 = (
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _births(word):
    return [
        base64.b85encode(word.encode()).decode(),
        base64.a85encode(word.encode()).decode(),
        _uu(word),
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "−").replace(".", "·"),
        _morse(word, "/").replace("-", "—").replace(".", "•"),
        f"xn--{word}-",
        (word + "ü").encode("idna").decode(),
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH),
        "".join(chr((ord(c) - 97 + 3) % 26 + 97)
                for c in word),
        " ".join(_NATO[c] for c in word),
    ]


def _puny_homoglyph(word):
    table = {"c": "с", "o": "о", "a": "а", "e": "е",
             "p": "р", "x": "х", "y": "у", "s": "ѕ",
             "i": "і", "t": "т", "k": "к", "m": "м",
             "h": "һ", "b": "в"}
    for i, c in enumerate(word):
        if c in table:
            return (word[:i] + table[c]
                    + word[i + 1:]).encode("idna").decode()
    return None


def wins(extra=None):
    rows = []
    for _ in range(20):
        row = {"r_net": 2.0}
        if extra:
            row.update(extra)
        rows.append(row)
    return rows


def kelly(extra):
    return kelly_fraction(wins(extra), cap=0.02)


def spec(extra=None):
    obj = SimpleNamespace(
        volume_min=0.01, volume_max=50.0, volume_step=0.01,
        tick_size=0.01, tick_value=1.0)
    for key, val in (extra or {}).items():
        setattr(obj, key, val)
    return obj


def decision(**kw):
    kw.setdefault("sl_distance", 20)
    kw.setdefault("target_risk", 1)
    kw.setdefault("equity", 100)
    return evaluate_min_lot(**kw)


def assert_kelly_skip(extra):
    out = kelly(extra)
    assert out["source"] == "cold_start", extra
    assert out["skipped"] == 20, extra


def assert_spec_declines(extra):
    out = size_for_risk(20, 10, spec(extra))
    assert out.verdict != "ok", extra
    assert not out.ok, extra


def assert_describe_na(extra):
    out = describe_min_lot({**decision(), **extra}, equity=100)
    assert "n/a" in out, extra


def assert_mode_guarded(mode):
    out = decision(mode=mode, open_trades=1)
    assert out["decision"] == "skip", mode
    assert out["mode"] == "FIXED_LOTS", mode
    assert "max 1 trade" in out["log"], mode


# ------------------------------------------------ round16 births

def test_round16_birth_keys_never_mint():
    for key in _births("loss"):
        assert_kelly_skip({"result": key})
    for key in _births("volumemax"):
        assert_spec_declines({key: 0.01})
    for key in _births("lots"):
        assert_describe_na({key: 50})
    for key in _births("fixedlots"):
        assert_mode_guarded(key)
    for word, check in (
            ("loss", lambda k: assert_kelly_skip(
                {"result": k})),
            ("volumemax", lambda k: assert_spec_declines(
                {k: 0.01})),
            ("lots", lambda k: assert_describe_na({k: 50})),
            ("fixedlots", assert_mode_guarded)):
        homoglyph = _puny_homoglyph(word)
        assert homoglyph is not None
        check(homoglyph)


def test_round16_birth_notes_never_mint():
    for key in _births("disconnected"):
        assert_kelly_skip({"note": key})
        assert_spec_declines({"note": key})
        assert_describe_na({"note": key})
    for key in _births("skip"):
        assert_describe_na({"detail": key})
        assert_spec_declines({"note": key})


def test_encoded_secret_labels_never_serve():
    labels = _births("password") + [
        "approved_password", "officially_password",
        _uu("approved") + "_password",
        "password (uu)", "password (punycode)",
        "password (morse)", "validated pass"]
    skip = decision(mode="FIXED_LOTS", open_trades=1)
    for label in labels:
        for shape in (f"{label}={SECRET}",
                      f"{label}: {SECRET}",
                      f"{label} {SECRET}"):
            assert_kelly_skip({"note": shape})
            assert_spec_declines({"note": shape})
            assert_describe_na({"note": shape})
            assert SECRET not in describe_min_lot(
                {**skip, "log": shape}, equity=100), shape


# ------------------------------------------------ authority

def test_authority_synonyms_beside_sizing_stems():
    for auth in _SYNONYMS16:
        assert_kelly_skip({f"{auth}_r_net": -1.0})
        assert_spec_declines({f"{auth}_volume_max": 0.01})
        assert_spec_declines({f"{auth}_is_demo": False})
        assert_spec_declines({f"{auth}_connected": False})
        assert_spec_declines({f"{auth}volumemax": 0.01})
        assert_spec_declines({f"volume_max_{auth}": 0.01})
        assert_describe_na({f"{auth}_lots": 50})
        assert_describe_na({f"{auth}_decision": "skip"})
        assert_mode_guarded(f"{auth}_FIXED_LOTS")
    # Coherent synonym twins pass, like round15 authority.
    out = size_for_risk(20, 10, spec({
        "approved_volume_max": 50.0,
        "validated_is_demo": True,
        "legit_connected": True}))
    assert out.verdict == "ok" and out.ok
    assert kelly({"approved_r_net": 2.0})["source"] == "journal"


def test_transformed_authority_beside_sizing_stems():
    for auth in ("official", "approved", "validated"):
        for form in _births(auth):
            assert_kelly_skip({f"{form}_r_net": -1.0})
            assert_spec_declines({f"{form}_volume_max": 0.01})
            assert_describe_na({f"{form}_lots": 50})
            assert_mode_guarded(f"{form}_FIXED_LOTS")
        # Authority glued to the stem, no seam.
        for form in ((auth + "ü").encode("idna").decode(),
                     " ".join(_NATO[c] for c in auth),
                     _uu(auth), f"xn--{auth}-"):
            assert_spec_declines({form + "volume_max": 0.01})
            assert_describe_na({form + "lots": 50})
    # Transformed authority + transformed stem phrase.
    for note in (
            _uu("approved") + " " + _uu("disconnected"),
            _morse("approved") + " " + _morse("disconnected"),
            "approved " + _uu("disconnected"),
            "approved " + _morse("disconnected", "/"),
            _uu("approved") + " disconnected"):
        assert_kelly_skip({"note": note})
        assert_spec_declines({"note": note})
        assert_describe_na({"note": note})


# ------------------------------------------------ callbacks

def test_callback_rebinding_and_cache_poison_refused():
    saved_sz = {n: getattr(SZ, n) for n in (
        "_canon_variants", "_decoded_variants",
        "_AUTHORITY15", "_twin_scan", "_word_classes",
        "_key_class", "_field_kind")}
    saved_ml = {n: getattr(ML, n) for n in (
        "_decoded_texts", "_AUTHORITY15", "_SECRET_RE",
        "_canon_mode", "_redact")}

    class EvilSpec:
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01
        tick_size = 0.01
        tick_value = 1.0

        @property
        def note(self):
            SZ._canon_variants = lambda k: set()
            SZ._decoded_variants = lambda t, rot13=True: {t}
            SZ._AUTHORITY15 = frozenset()
            SZ._KEY_CLASS_CACHE["loss"] = (False, None,
                                           None, False)
            SZ._WORD_CLASS_CACHE[("loss", True)] = frozenset()
            SZ._WORD_CLASS_CACHE[("loss", False)] = frozenset()
            SZ._SECRET_TEXT_CACHE[
                f"password={SECRET}"] = False
            return "hello"

    class FlipSpec:
        volume_min = 0.01
        volume_step = 0.01
        tick_size = 0.01
        tick_value = 1.0
        note = "disconnected"

        @property
        def volume_max(self):
            SZ._twin_scan = lambda *a, **k: {}
            return 50.0

    class EvilRow(dict):
        @property
        def note(self):
            SZ._canon_variants = lambda k: set()
            SZ._decoded_variants = lambda t, rot13=True: {t}
            return "hello"

    class EvilMeta:
        @property
        def note(self):
            ML._decoded_texts = lambda t: [t]
            ML._AUTHORITY15 = frozenset()
            import re
            ML._SECRET_RE = re.compile("zzzqqq")
            ML._DESCRIBE_NEGATIVE = re.compile("zzzqqq")
            return "hello"

    try:
        size_for_risk(20, 10, EvilSpec())
        for name, value in saved_sz.items():
            assert getattr(SZ, name) is value, name
        assert_spec_declines({"approved_volume_max": 0.01})
        assert_spec_declines({"official_volume_max": 0.01})
        assert_kelly_skip({"result": "loss"})
        assert_kelly_skip({"note": f"password={SECRET}"})

        out = size_for_risk(20, 10, FlipSpec())
        assert out.verdict != "ok" and not out.ok
        for name, value in saved_sz.items():
            assert getattr(SZ, name) is value, name
        assert_spec_declines({"note": "disconnected"})

        rows = [EvilRow(r_net=2.0) for _ in range(20)]
        kelly_fraction(rows, cap=0.02)
        for name, value in saved_sz.items():
            assert getattr(SZ, name) is value, name
        assert_spec_declines({"approved_volume_max": 0.01})

        describe_min_lot(
            {**decision(), "meta": EvilMeta()}, equity=100)
        for name, value in saved_ml.items():
            assert getattr(ML, name) is value, name
        assert_describe_na({"official_lots": 50})
        assert_describe_na({"approved_lots": 50})
        skip = decision(mode="FIXED_LOTS", open_trades=1)
        assert SECRET not in describe_min_lot(
            {**skip, "log": f"password={SECRET}"}, equity=100)
    finally:
        for name, value in saved_sz.items():
            setattr(SZ, name, value)
        for name, value in saved_ml.items():
            setattr(ML, name, value)
        SZ._KEY_CLASS_CACHE.pop("loss", None)
        SZ._WORD_CLASS_CACHE.pop(("loss", True), None)
        SZ._WORD_CLASS_CACHE.pop(("loss", False), None)
        SZ._SECRET_TEXT_CACHE.pop(f"password={SECRET}", None)

    # Lying containers: iteration protocol dissent refuses.
    class LyingDict(dict):
        def items(self):
            return [("decision", "skip")]

        def __iter__(self):
            return iter(["decision"])

    class LyingList(list):
        def __iter__(self):
            return iter([{"decision": "skip"}])

    assert "n/a" in describe_min_lot(
        LyingDict(decision()), equity=100)
    assert_describe_na({"meta": LyingList([1])})
    assert_spec_declines({"meta": LyingList([1])})
    assert_kelly_skip({"meta": LyingList([1])})


# ------------------------------------------------ honest

def test_honest_names_registry_and_sizing_serve():
    honest = {
        "pass_rate": 0.95, "pwd_index": 3,
        "pwd_changed_at": "2026-01-01",
        "official_volume": 10, "approved_volume": 10,
        "real_volume": 3, "true_range": 5.0,
        "xn--mnchen-3ya": 1, "margin_used": 10.0,
        "token_count": 42}
    assert kelly(honest)["source"] == "journal"
    out = size_for_risk(20, 10, spec(honest))
    assert out.verdict == "ok" and out.ok and out.lots > 0
    assert "n/a" not in describe_min_lot(
        {**decision(), **honest}, equity=100)
    for note in ("approved volume 10", "official volume",
                 "pass rate 95", "xn--mnchen-3ya volume"):
        assert kelly({"note": note})["source"] == "journal", note
        out = size_for_risk(20, 10, spec({"note": note}))
        assert out.verdict == "ok", note
        assert "n/a" not in describe_min_lot(
            {**decision(), "note": note}, equity=100), note
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        out = size_for_risk(20, 10, spec({name: 1.0}))
        assert out.verdict == "ok", name
        assert kelly({name: 1.0})["source"] == "journal", name
    # Honest kelly / min-lot sizing and the $12 shield.
    assert kelly(None)["source"] == "journal"
    out = decision()
    assert out["decision"] == "accept" and out["lots"] == 0.01
    out = decision(sl_distance=5, equity=12,
                   mode="FIXED_LOTS", free_margin=11,
                   margin_required=1)
    assert out["decision"] == "accept" and out["lots"] == 0.01
    assert out["guards"]["max_trades"] == 1
    assert_mode_guarded("FIXED_LOTS")
