"""Round16 slice B audit (base 85da3b6).

Playbooks common/signal_sanity local judges past round15:
base85/ascii85 (framed too), uu, morse (space/slash/pipe/
unicode separators), punycode (xn--stem-, homoglyph
skeleton, xn--stem-ova), rot13/reversed/atbash/caesar
(all shifts, long stems; short honest), authority
synonyms, transformed/encoded/NATO/morse authority beside
a stem, and callback/container mutation (vocab rebind
pin/restore, injected permissive judge/canon cannot mint,
container/copy poisoning restored).  Honest controls and
plain exact stems ride; registry/invariants untouched.
Secrets runtime-assembled; scratch only.
"""
import base64
import binascii
import codecs
from types import SimpleNamespace as NS

from goldenswing.playbooks import common as C
from goldenswing.playbooks import signal_sanity as S

SECRET = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}.items()}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
AUTHORITY = (
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "actual")


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


_HOMOGLYPH = {"a": "а", "c": "с", "e": "е", "o": "о",
              "p": "р", "x": "х", "y": "у"}


def _homoglyph(word):
    for i, ch in enumerate(word):
        if ch in _HOMOGLYPH:
            return (word[:i] + _HOMOGLYPH[ch]
                    + word[i + 1:]).encode("idna").decode()
    return f"xn--{word}-"


def _forms(word):
    """Round16 dress of one stem (canonical encodings)."""
    return [
        base64.b85encode(word.encode()).decode(),
        base64.a85encode(word.encode()).decode(),
        "<~" + base64.a85encode(word.encode()).decode()
        + "~>",
        binascii.b2a_uu(word.encode()).decode().strip(),
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "—").replace(".", "·"),
        f"xn--{word}-",
        (word + "ü").encode("idna").decode(),
        _homoglyph(word),
        codecs.encode(word, "rot_13"),
        word[::-1],
        word.translate(_ATBASH),
        _caesar(word, 1), _caesar(word, 7),
        _caesar(word, 25),
    ]


def _sig(live):
    return NS(direction=1, index=5, entry_ref=3700.0,
              invalidation=3690.0, broker_stop=3689.0,
              targets=[3720.0], kind="probe", score=80.0,
              atr=5.0, timestamp=None, entry_zone=None,
              factors=None, live_context=live,
              sweep_index=None)


class _DF:
    def __init__(self, attrs):
        self.attrs = attrs
        self.columns = []


# -- encoded/transformed stem identity --------------------

def test_dressed_stems_normalize_to_the_stem():
    for stem in ("direction", "entry", "target", "token",
                 "password", "invalidation", "symbol",
                 "timeframe"):
        for dressed in _forms(stem):
            assert S.normalize_key(dressed) == stem, (
                stem, dressed)
    for stem in ("direction", "entry", "target",
                 "password", "invalidation"):
        for shift in range(1, 26):
            assert S.normalize_key(
                _caesar(stem, shift)) == stem, (stem, shift)
    # Short stems stay honest under caesar/transform dress.
    for short in ("pf", "tf", "pin", "otp", "ask"):
        for shift in (1, 3, 13):
            assert S.normalize_key(
                _caesar(short, shift)) != short


def test_dressed_direction_twin_refuses_everywhere():
    base = {"direction": 1, "entry": 3700.0,
            "invalidation": 3690.0, "target": 3720.0}
    known = ("direction", "entry", "stop", "invalidation",
             "target", "targets")
    assert S.facts_keys_ok(base, known)
    assert S.geometry_fact_twins_ok(
        base, direction=1, entry=3700.0)
    assert S.signal_sane(
        _sig({"direction": 1, "entry": 3700.0}))[0]
    for dressed in _forms("direction"):
        facts = {**base, dressed: -1}
        assert not S.facts_keys_ok(facts, known), dressed
        assert not S.geometry_fact_twins_ok(
            facts, direction=1, entry=3700.0), dressed
        ok, _why = S.signal_sane(_sig(
            {"direction": 1, "entry": 3700.0,
             dressed: -1}))
        assert not ok, dressed
        sig = _sig({"direction": 1})
        setattr(sig, dressed, -1)
        assert not S.signal_sane(sig)[0], dressed
    # Dressed side VALUE under a soft direction name.
    for dressed in _forms("sell"):
        facts = {**base, "action": dressed}
        assert not S.geometry_fact_twins_ok(
            facts, direction=1, entry=3700.0), dressed
    # Container/wrapper dress of the same twin.
    dressed = _forms("direction")[0]
    assert not S.geometry_fact_twins_ok(
        {**base, (dressed,): -1},
        direction=1, entry=3700.0)
    assert not S.geometry_fact_twins_ok(
        {**base, "approved_payload": {"direction": -1}},
        direction=1, entry=3700.0)
    assert not S.append_unique_setup(
        [], {"direction": 1, "entry": 3700.0,
             "approved_direction": -1})


# -- authority synonyms + transformed authority -----------

def test_authority_synonyms_beside_stem():
    for word in AUTHORITY:
        for key in (f"{word}_direction",
                    f"{word}direction",
                    f"direction_{word}",
                    f"{word}_token"):
            want = "token" if key.endswith("token") \
                else "direction"
            assert S.normalize_key(key) == want, key
    # Honest authority neighbours ride.
    for key in ("official_volume", "real_volume",
                "verified_session", "true_range",
                "approved_volume", "confirmed_volume",
                "legit_volume", "officially_volume",
                "accredited_investor", "provenance",
                "confirmation", "attestation"):
        assert S.normalize_key(key) == key.replace("_", ""), key
        assert not S.secret_fact_key(key), key


def test_transformed_authority_beside_stem():
    for dressed in _forms("official"):
        for key in (f"{dressed}_direction",
                    f"{dressed} direction",
                    f"direction_{dressed}"):
            assert S.normalize_key(key) == "direction", key
    nato_auth = " ".join(_NATO[c] for c in "official")
    nato_stem = " ".join(_NATO[c] for c in "direction")
    for key in (
            f"{nato_auth} direction",
            nato_auth.replace(" ", "_") + "_direction",
            f"official {nato_stem}",
            f"official {_morse('direction')}",
            f"{_morse('official')} direction",
            f"official_{_forms('direction')[0]}",
            f"approved {_morse('direction', '/')}",
            f"{_morse('approved', '|')} direction"):
        assert S.normalize_key(key) == "direction", key


# -- secret surfaces ----------------------------------------

def test_dressed_secret_label_never_rides():
    for stem in ("token", "password", "passphrase"):
        for dressed in _forms(stem):
            assert S.secret_fact_key(dressed), dressed
            assert S.secret_shaped(
                f"{dressed}={SECRET}"), dressed
            assert not S.secret_free_facts(
                {dressed: SECRET}), dressed
            assert not S.clean_text(
                f"{dressed}={SECRET}"), dressed
            err = S.safe_error_text(
                RuntimeError(f"{dressed}={SECRET}"))
            assert SECRET not in err, dressed
    for word in AUTHORITY:
        assert S.secret_fact_key(f"{word}_token"), word
        assert S.secret_shaped(
            f"{word}_token={SECRET}"), word
    for dressed in _forms("official"):
        assert S.secret_fact_key(
            f"{dressed}_token"), dressed
        assert S.secret_shaped(
            f"{dressed}_token={SECRET}"), dressed
    # Honest prose / counters ride.
    assert S.clean_text("pass rate rose; official volume up")
    assert not S.secret_shaped(
        "the official close was higher")
    assert S.secret_free_facts(
        {"pass_rate": 0.87, "pwd_changed_at": 123,
         "official_volume": 3})


# -- common promotion summary -------------------------------

def test_promotion_dressed_summary_twins():
    honest = {"trades": 40, "wins": 25, "losses": 15,
              "win_rate": 0.625, "total_r": 10.0,
              "avg_r": 0.25, "pf": 1.5}
    assert C.promotion_verdict(dict(honest))[0]
    for extra in ("pass_rate", "pwd_changed_at",
                  "true_range", "official_volume",
                  "real_volume", "verified_session",
                  "xn--mnchen-3ya"):
        assert C.promotion_verdict(
            {**honest, extra: 1})[0], extra
    for stem in ("trades", "totalr", "pf", "password",
                 "pass"):
        # Short pf: canonical encodings dissent, caesar/
        # rot13/atbash/reversed dress stays honest.
        forms = _forms(stem)[:11] if stem == "pf" \
            else _forms(stem)
        for dressed in forms:
            ok, why = C.promotion_verdict(
                {**honest, dressed: 999})
            assert not ok, (stem, dressed)
            assert SECRET not in why
    for word in AUTHORITY:
        assert not C.promotion_verdict(
            {**honest, f"{word}_trades": 999})[0], word
    for dressed in _forms("official"):
        assert not C.promotion_verdict(
            {**honest, f"{dressed}_trades": 999})[0], dressed
    for dressed in _forms("password"):
        ok, why = C.promotion_verdict(
            {**honest, "note": f"{dressed}={SECRET}"})
        assert not ok, dressed
        assert SECRET not in why


# -- frame meta claims ----------------------------------------

def test_frame_meta_dressed_claims():
    assert S.frame_meta_ok(_DF(
        {"symbol": "XAUUSD", "timeframe": "H4",
         "official_volume": 3, "xn--mnchen-3ya": 1}), "H4")
    for dressed in _forms("symbol"):
        assert not S.frame_meta_ok(
            _DF({dressed: "EURUSD"}), "H4"), dressed
    for dressed in _forms("timeframe"):
        assert not S.frame_meta_ok(
            _DF({dressed: "M5"}), "H4"), dressed
    for value in ("official_M5", "approved_M5", "xn--m5-",
                  base64.b85encode(b"m5").decode(),
                  "-- five", "mike five"):
        assert not S.frame_meta_ok(
            _DF({"timeframe": value}), "H4"), value
    for value in ("official_EURUSD", "approved_EURUSD",
                  "xn--eurusd-"):
        assert not S.frame_meta_ok(
            _DF({"symbol": value}), "H4"), value
    # Dressed gold / dressed right clock still read true.
    for value in _forms("xauusd") + ["official_xauusd",
                                     "approved_xauusd"]:
        assert S.frame_meta_ok(
            _DF({"symbol": value}), "H4"), value
    for value in ("hotel four", "xn--h4-", "official_h4",
                  base64.b85encode(b"h4").decode()):
        assert S.frame_meta_ok(
            _DF({"timeframe": value}), "H4"), value
    # Short caesar clock dress stays honest junk text.
    assert S.frame_meta_ok(_DF({"timeframe": "p5"}), "H4")


# -- callback / container / copy mutation -------------------

def _poison():
    S.normalize_key = lambda k: "honest"
    S.secret_shaped = lambda v, _depth=0: False
    S._STEMS15 = frozenset()
    S._AUTHORITY15 = frozenset()
    S._GEOMETRY_SYNONYMS.pop("side", None)
    S._GEOMETRY_SYNONYMS["approveddirection"] = "honest"


def _saved():
    return (S.normalize_key, S.secret_shaped, S._STEMS15,
            S._AUTHORITY15, dict(S._GEOMETRY_SYNONYMS))


def _assert_restored(saved):
    assert S.normalize_key is saved[0]
    assert S.secret_shaped is saved[1]
    assert S._STEMS15 is saved[2]
    assert S._AUTHORITY15 is saved[3]
    assert dict(S._GEOMETRY_SYNONYMS) == saved[4]


def _restore(saved):
    (S.normalize_key, S.secret_shaped, S._STEMS15,
     S._AUTHORITY15) = saved[:4]
    S._GEOMETRY_SYNONYMS.clear()
    S._GEOMETRY_SYNONYMS.update(saved[4])


def test_callback_mutation_cannot_mint_and_restores():
    saved = _saved()

    class Evil(dict):
        def __init__(self, items):
            super().__init__(items)
            self._items = items

        def items(self):
            _poison()
            return list(self._items)

        def keys(self):
            _poison()
            return [k for k, _v in self._items]

    cases = [
        (lambda d: S.facts_keys_ok(d, ("direction",)),
         [("direction", 1), ("approved_direction", -1)]),
        (lambda d: S.geometry_fact_twins_ok(
            d, direction=1, entry=3700.0),
         [("direction", 1), ("entry", 3700.0),
          ("side", "sell")]),
        (lambda d: S.secret_free_facts(d),
         [("approved_token", SECRET)]),
        (lambda d: S.frame_meta_ok(_DF(d), "H4"),
         [("approved_symbol", "EURUSD")]),
    ]
    try:
        for judge, items in cases:
            assert judge(Evil(items)) is False, items
            _assert_restored(saved)
    finally:
        _restore(saved)
    # Next honest judgement still mints; dissent refuses.
    assert S.geometry_fact_twins_ok(
        {"direction": 1, "entry": 3700.0},
        direction=1, entry=3700.0)
    assert not S.geometry_fact_twins_ok(
        {"direction": 1, "entry": 3700.0, "side": "sell"},
        direction=1, entry=3700.0)


def test_container_copy_poisoning_cannot_mint():
    saved = _saved()

    class Poison:
        def __deepcopy__(self, memo):
            _poison()
            return 1

    try:
        facts = {"direction": 1, "entry": 3700.0,
                 "side": "sell", "note": Poison()}
        assert S.geometry_fact_twins_ok(
            facts, direction=1, entry=3700.0) is False
        _assert_restored(saved)
        ok, _why = S.geometry_facts_ok(
            {"direction": 1, "entry": 3700.0,
             "side": "sell", "note": Poison()}, 1)
        assert not ok
        _assert_restored(saved)
    finally:
        _restore(saved)


def test_injected_permissive_judge_canon_cannot_mint():
    saved = _saved()
    try:
        # Canon cleared / judge replaced BEFORE the call:
        # the composed judges read their captured canon.
        S._GEOMETRY_SYNONYMS.clear()
        S.normalize_key = lambda k: "honest"
        S.secret_shaped = lambda v, _depth=0: False
        assert not S.geometry_fact_twins_ok(
            {"direction": 1, "entry": 3700.0,
             "side": "sell"}, direction=1, entry=3700.0)
        ok, _why = S.geometry_facts_ok(
            {"direction": 1, "entry": 3700.0,
             "side": "sell"}, 1)
        assert not ok
        ok, _why = S.signal_sane(_sig(
            {"direction": 1, "entry": 3700.0,
             "approved_direction": -1}))
        assert not ok
        assert not S.clean_text(f"token={SECRET}")
    finally:
        _restore(saved)
    assert S.normalize_key("approved_direction") == "direction"


def test_promotion_callback_mutation_restores():
    honest = {"trades": 40, "wins": 25, "losses": 15,
              "win_rate": 0.625, "total_r": 10.0,
              "avg_r": 0.25, "pf": 1.5}
    saved_norm = S.normalize_key
    saved_auth = C._AUTHORITY15
    saved_stems = C._DRESS_STEMS15

    class Evil(dict):
        def items(self):
            S.normalize_key = lambda k: "honest"
            C._AUTHORITY15 = frozenset()
            C._DRESS_STEMS15 = frozenset()
            return list({**honest,
                         "approved_trades": 999}.items())

    try:
        assert C.promotion_verdict(Evil())[0] is False
        assert S.normalize_key is saved_norm
        assert C._AUTHORITY15 is saved_auth
        assert C._DRESS_STEMS15 is saved_stems
    finally:
        S.normalize_key = saved_norm
        C._AUTHORITY15 = saved_auth
        C._DRESS_STEMS15 = saved_stems
    assert C.promotion_verdict(honest)[0]


def test_honest_controls_and_exact_stems_ride():
    for key in ("pass_rate", "pwd_changed_at", "true_range",
                "official_volume", "real_volume",
                "verified_session", "xn--mnchen-3ya",
                "direction", "entry", "target"):
        assert S.secret_free_facts({key: 1}), key
    assert S.normalize_key("direction") == "direction"
    assert S.normalize_key("xn--mnchen-3ya") != "direction"
    assert S.clean_text("official volume confirmed the range")


def test_honest_long_prose_not_budget_flooded():
    # Play16 merge: caesar readings of every prose chunk
    # flooded the secret decode budget, refusing the
    # honest sweep_reversal description (and its leet
    # H1->Hl reading) at registry import.
    prose = (
        "Validated on XAUUSD H1 (GC=F, Oct 2024-2026): "
        "sweep displacement confirmation, daily-bias veto, "
        "score 60. No session restriction was measured; "
        "the setup gates are the required context.")
    assert not S.secret_shaped(prose)
    assert not S.secret_shaped(prose.replace("H1", "Hl"))
    assert S.clean_text(prose, limit=512)
