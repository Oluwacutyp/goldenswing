"""Census round16 slice A: registry declaration births,
double dress, authority synonyms, checksummed caches and
callback pin/restore past census15a / play16c.

Failing-first pins on base 11117fbc: seam-chunked
(_ . / : ; |) base85/ascii85/uu/punycode/caesar dissent
and dot-seamed morse declared clean; double dress
(b85-of-b85, b64/b85 mixes, a85-of-b85, caesar/reversed/
rot13/atbash/uu of b85, chunked-double) of dissent and
of secret labels/payloads declared; "refused" was not
dissent vocab at all; the authority synonyms
authenticated/real/true/valid/recognized/recognised
beside a census identity (prose and name twin) declared,
and transformed/double/chunked authority beside the
identity read clean; a forged-authority description
naming its OWN playbook declared (the identity was not
yet recorded, and a pre-judged clean verdict was served
from cache); a construction callback restamping a
registered victim class, planting a global in its
module, or mutating its hunting ground declared and
persisted.  Honest pins: pass_rate, official/real
volume, true_range, xn--mnchen-3ya, session,
token_count, pwd_index and all 139 registry
names/descriptions declare.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs
import sys

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks.base import Playbook

VAL = "abcd" + "1234" + "efgh"
SEPS = ("_", ".", "/", ":", ";", "|")
AUTHORITY = (
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative", "accredited",
    "attested", "sanctioned", "vetted", "proven",
    "recognized", "recognised", "validated", "authorised",
    "authorized", "authentic", "definitive", "legit",
    "officially")
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo", "foxtrot",
     "golf", "hotel", "india", "juliett", "kilo", "lima",
     "mike", "november", "oscar", "papa", "quebec", "romeo",
     "sierra", "tango", "uniform", "victor", "whisky",
     "xray", "yankee", "zulu"]))
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--.."]))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _chunk(text, sep, width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _caesar(text, shift=3):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26))
        + "".join(chr((i + shift) % 26 + 65)
                  for i in range(26))))


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _nato(word):
    return " ".join(_NATO[c] for c in word)


def _morse(word):
    return " ".join(_MORSE[c] for c in word)


def _braille(word):
    return "".join(_BRAILLE[c] for c in word)


def _puny(word):
    return "xn--" + word + "-"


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
    return type("Stub16_" + name, (Playbook,), body)


def _refused(name, cls=None, **kw):
    desc = kw.pop("description", None)
    if cls is None:
        attrs = {"description": desc} if desc is not None \
            else {}
        cls = _stub(name, **attrs)
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, cls, "H1", R.ROUTE_H1_ROSTER,
                       **kw)


def _declares(name, cls=None, **kw):
    desc = kw.pop("description", None)
    if cls is None:
        attrs = {"description": desc} if desc is not None \
            else {}
        cls = _stub(name, **attrs)
    spec = R.PlaybookSpec(name, cls, "H1",
                          R.ROUTE_H1_ROSTER, **kw)
    assert spec.name == name
    return spec


def _double(word):
    return [
        _b85(_b85(word)), _b64(_b85(word)),
        _b85(_b64(word)), _a85(_b85(word)),
        _caesar(_b85(word)), _b85(word)[::-1],
        codecs.encode(_b85(word), "rot_13"),
        _atbash(_b85(word)), _uu(_b85(word)),
        _b64(_b64(word)), _b85(_uu(word)),
        _uu(_uu(word)), _a85(_a85(word)),
        _chunk(_b85(_b85(word)), ":", 3),
        _chunk(_b85(word), ";"),
    ]


def _seam(word):
    plain = word.replace(" ", "")
    forms = [_b85(word), _a85(word), _uu(word),
             _caesar(plain), _puny(plain)]
    out = [_chunk(form, SEPS[i % len(SEPS)])
           for i, form in enumerate(forms * 2)]
    out += [_chunk(_b85(word), sep) for sep in SEPS]
    out.append(".".join(_MORSE[c] for c in plain))
    out.append(_morse(plain))
    return out


# --------------------------- seam / double dissent

@pytest.mark.parametrize(
    "word", ["shadow only", "halted", "disabled",
             "refused", "donottrade"])
def test_seam_chunked_dissent_refused(word):
    for dressed in _seam(word):
        assert R._phrase_dissent(dressed), (word, dressed)
        assert not R._clean_text(dressed, limit=4000), \
            (word, dressed)


@pytest.mark.parametrize(
    "word", ["shadow only", "halted", "disabled",
             "refused"])
def test_double_dress_dissent_refused(word):
    for dressed in _double(word):
        assert R._phrase_dissent(dressed), (word, dressed)
        assert not R._clean_text(dressed, limit=4000), \
            (word, dressed)


def test_seam_double_declaration_refused():
    _refused("seam16_shape", description=_chunk(
        _b85("shadow only"), "."))
    _refused("double16_shape", description=_b85(
        _b85("shadow only")))
    _refused("refused16_shape", description=_b85("refused"))
    _declares("honest16_shape",
              description="level reclaim, live on demo")


# --------------------------- dressed secrets

@pytest.mark.parametrize("label", ["password", "token",
                                   "secret"])
def test_double_seam_secret_label_refused(label):
    forms = [_b85(label), _a85(label), _uu(label),
             _morse(label), _puny(label), _caesar(label),
             _b85(_b85(label)), _b64(_b85(label)),
             _chunk(_b85(label), ":"),
             _chunk(_a85(label), ";"),
             _chunk(_uu(label), "|"),
             _b85(label)[::-1], _caesar(_b85(label))]
    for dressed in forms:
        text = f"{dressed}={VAL}"
        assert R._secret_dressed(text), text
        assert not R._clean_text(text, limit=4000), text


@pytest.mark.parametrize("label", ["password", "token"])
def test_double_seam_secret_payload_refused(label):
    payload = f"{label}={VAL}"
    forms = [_b85(payload), _a85(payload), _uu(payload),
             _b85(_b85(payload)), _b64(_b85(payload)),
             _chunk(_b85(payload), "."),
             _chunk(_a85(payload), "/"),
             _caesar(payload), _morse(label)]
    for dressed in forms:
        assert R._secret_dressed(dressed), dressed
        assert not R._clean_text(dressed, limit=4000), \
            dressed


def test_secret_declaration_refused():
    _refused("secret16_shape", description=(
        _chunk(_b85("password"), ":") + "=" + VAL))


# --------------------------- authority synonyms

def test_authority_synonyms_beside_identity_refused():
    for auth in AUTHORITY:
        assert R._phrase_dissent(f"{auth} qm_m5"), auth
    for auth in ("authenticated", "real", "true", "valid",
                 "recognized", "recognised", "official"):
        assert R._phrase_dissent(f"{auth}_qm_m5"), auth
        assert R._phrase_dissent(f"qm_m5 {auth}"), auth
        assert R._phrase_dissent(f"{auth}qm_m5"), auth
        assert R._phrase_dissent(
            f"{auth} version of qm_m5"), auth
    for auth in AUTHORITY[::5]:
        assert R._phrase_dissent(
            f"{auth} shadow only"), auth


@pytest.mark.parametrize("name", [
    "authenticated_qm_m5", "valid_qm_m5",
    "recognized_qm_m5", "recognised_qm_m5",
    "valid_hot_scalp", "authenticated_hot_scalp",
])
def test_authority_synonym_twin_names_refused(name):
    _refused(name)


def test_transformed_authority_beside_identity_refused():
    forms = [_b85, _a85, _uu, _morse, _nato, _braille,
             _caesar, _puny,
             lambda w: codecs.encode(w, "rot_13"),
             lambda w: w[::-1], _atbash]
    for fn in forms:
        for auth in ("official", "authenticated", "valid",
                     "recognized"):
            assert R._phrase_dissent(
                f"{fn(auth)} qm_m5"), (fn, auth)
    for dressed in (
            _b85(_b85("official")) + " qm_m5",
            _chunk(_b85("official"), ":") + " qm_m5",
            _chunk(_a85("official"), ";") + " qm_m5",
            _chunk(_uu("official"), "|") + " qm_m5",
            _caesar(_b85("official")) + " qm_m5",
            _b85("official")[::-1] + " qm_m5",
            _nato("official").replace(" ", "_") + " qm_m5",
            _morse("official").replace(" ", "/") + " qm_m5",
            ".".join(_braille("official")) + " qm_m5",
            "official " + _b85(_b85("qm_m5")),
            "official " + _chunk(_b85("qm_m5"), ":")):
        assert R._phrase_dissent(dressed), dressed


# --------------------------- checksummed caches

def test_poisoned_clean_cache_never_declares_clean():
    # A verdict pre-judged before the identity exists is
    # not the verdict beside the declared identity, and a
    # forged cache entry is never served.
    assert R._clean_text(
        "official cacheprobe16", limit=4000)
    _refused("cacheprobe16",
             description="official cacheprobe16")
    cache = getattr(R, "_CLEAN_TEXT_CACHE", None)
    if isinstance(cache, dict):
        cache[("shadow only", 4000, None)] = (True, 0)
        cache[("shadow only", 4000)] = (True, 0)
    assert not R._clean_text("shadow only", limit=4000)
    _refused("cacheplant16", description="shadow only")
    remainders = getattr(
        R, "_AUTHORITY_REMAINDERS_CACHE", None)
    if isinstance(remainders, dict):
        remainders["valid_qm_m5"] = (
            frozenset({"valid_qm_m5"}), 0)
    _refused("valid_qm_m5")


def test_callback_minted_cache_verdict_refused():
    # A verdict minted while the identity is temporarily
    # removed from the declared vocab (and the vocab then
    # restored) must not judge a later declaration: the
    # cache entry is checksummed against the declared
    # identity state it was minted under.
    saved = {key: value
             for key, value in R._DECLARED_VOCAB.items()
             if value == "qm_m5"}
    try:
        for key in saved:
            del R._DECLARED_VOCAB[key]
        assert R._clean_text("official qm_m5", limit=4000)
    finally:
        R._DECLARED_VOCAB.update(saved)
    assert not R._clean_text("official qm_m5", limit=4000)
    _refused("mintcache16",
             description="official qm_m5")
    assert "qm_m5" in set(R._DECLARED_VOCAB.values())


# --------------------- callback pin / restore

def test_callback_cannot_restamp_registered_victim():
    victim = R.PLAYBOOK_REGISTRY[0].playbook_class
    orig_desc = victim.description
    module = sys.modules[victim.__module__]
    orig_excluded = set(victim.hunting_ground.excluded)

    def poison_class(self):
        victim.description = "shadow only"

    def poison_module(self):
        module._census16_sentinel = object()

    def poison_hunting(self):
        victim.hunting_ground.excluded.add(
            ("regime", "shadowonly"))

    try:
        _refused("victim16_a", _stub(
            "victim16_a", init=poison_class))
        assert victim.description == orig_desc
        _refused("victim16_b", _stub(
            "victim16_b", init=poison_module))
        assert not hasattr(module, "_census16_sentinel")
        _refused("victim16_c", _stub(
            "victim16_c", init=poison_hunting))
        assert set(victim.hunting_ground.excluded) == \
            orig_excluded
    finally:
        victim.description = orig_desc
        if hasattr(module, "_census16_sentinel"):
            del module._census16_sentinel
        victim.hunting_ground.excluded.clear()
        victim.hunting_ground.excluded.update(orig_excluded)
    _declares("victim16_honest")


# --------------------------- honest controls

def test_honest_controls_stand():
    for text in ("pass_rate=0.87", "pass_rate rose",
                 "official_volume=123", "official volume",
                 "official session", "real_volume=5",
                 "real level reclaimed, live on demo",
                 "true_range=1.2",
                 "true range expanded, live on demo",
                 "xn--mnchen-3ya", "session_open",
                 "session london overlap, live on demo",
                 "token_count=42", "pwd_index=3",
                 "pwd_index rose",
                 "valid level reclaimed, live on demo",
                 "authenticated session open, live on demo",
                 "recognized sweep reclaim, live on demo",
                 "level 1.5/2.0 reclaim, live on demo",
                 "ratio 3:1 at the level, live on demo"):
        assert R._clean_text(text, limit=4000), text
        assert not R._secret_dressed(text), text
    _declares("valid_new_shape16")
    _declares("authenticated_breakout16")
    _declares("recognized_sweep16")


def test_composed_registry_139_intact():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    partitions = (R.ROSTER_SPECS + R.NATIVE_SPECS
                  + R.VOL_SPECS + R.TREND_SPECS
                  + R.AUCTION_SPECS + R.REVERSION_SPECS
                  + R.SESSION_SPECS)
    assert sorted(s.name for s in partitions) == \
        sorted(R.PLAYBOOK_NAMES)
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec, spec.name
        assert R._clean_text(
            spec.playbook_class.description, limit=4000), \
            spec.name
        assert R._clean_text(
            spec.playbook_class.context_description,
            limit=4000), spec.name
    _declares("census16_new_shape")
