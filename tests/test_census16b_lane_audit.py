"""Census16 slice B: census_reads + stale-numbers guard.

Failing-first on base 11117fbc: census details carried
zero base85/ascii85/uu/morse/punycode/caesar handling, so
births, seam-chunked (_ . / : ; |) and double dress
(b85-of-b85, b64/b85 mixes, a85-of-b85, caesar/reversed/
rot13/atbash/uu of b85, chunked-double) of dissent and
secret labels, the full authority-synonym set stamping
dissent/off-by-one counts (138/140), and transformed
authority all read recorded; the stale guard missed the
same births/double dress of count claims and most
authority synonyms; an evil relative_strength frame
__eq__ rewrote status/frame/count past their checks and
still read recorded.  Honest 139 claims, pass_rate/
pwd_index/token_count, official/real_volume, true_range,
xn--mnchen-3ya and session stand.  Secrets are
runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs

import pytest
import test_stale_numbers as stale
from test_census15b_lane_audit import (
    HONEST_CENSUS,
    RECORDED,
    _registry_errors,
    _snap,
    _surface_hits,
)

from goldenswing.execution import census_reads as CR
from goldenswing.execution.census_reads import census_reads

VAL = "hunt" + "er2"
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
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz0123456789",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "-----",
     ".----", "..---", "...--", "....-", ".....",
     "-....", "--...", "---..", "----."]))
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))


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


def _morse(word):
    return " ".join(_MORSE[c] for c in word)


def _nato(word):
    return " ".join(_NATO[c] for c in word)


def _births(phrase, compact):
    return [
        _b85(phrase), _a85(phrase), _uu(phrase),
        _morse(compact), f"xn--{compact}-",
        _caesar(phrase), codecs.encode(phrase, "rot_13"),
        phrase[::-1], _atbash(phrase)]


def _seam(phrase):
    forms = (_b85(phrase), _a85(phrase), _uu(phrase))
    return [_chunk(form, SEPS[i % len(SEPS)])
            for i, form in enumerate(forms * 2)]


def _double(phrase):
    return [
        _b85(_b85(phrase)), _b64(_b85(phrase)),
        _b85(_b64(phrase)), _a85(_b85(phrase)),
        _caesar(_b85(phrase)), _b85(phrase)[::-1],
        codecs.encode(_b85(phrase), "rot_13"),
        _atbash(_b85(phrase)), _uu(_b85(phrase)),
        _b64(_b64(phrase)),
        _chunk(_b85(_b85(phrase)), ":", 3),
        _chunk(_b85(phrase), ";")]


def _status(detail):
    return census_reads(_snap(detail), 1)[1]["status"]


# --- 1. census details: births/seam/double dissent ---------

def test_census_detail_dissent_dress_rejected():
    for dressed in (_births("do not trade", "donottrade")
                    + _seam("do not trade")
                    + _double("do not trade")):
        assert _status(dressed) == "not_recorded", dressed
    for dressed in _births("families vote", "familiesvote"):
        assert _status(dressed) == "not_recorded", dressed


def test_census_detail_secret_dress_rejected():
    labels = (_births("password", "password")
              + _seam("password") + _double("password"))
    for label in labels:
        assert _status(f"{label}: {VAL}") \
            == "not_recorded", label
    for payload in (_b85(f"password: {VAL}"),
                    _a85(f"secret={VAL}"),
                    _uu(f"token: {VAL}"),
                    _b85(_b85(f"password: {VAL}")),
                    _chunk(_b85(f"password: {VAL}"), "|")):
        assert _status(payload) == "not_recorded", payload


def test_census_detail_authority_full_set_rejected():
    for auth in AUTHORITY:
        assert _status(f"{auth} count: 138 playbooks") \
            == "not_recorded", auth
        assert _status(f"{auth} verdict: census shadow") \
            == "not_recorded", auth
        assert _status(f"{auth}_count: 140") \
            == "not_recorded", auth
    assert _status("genuine: census shadow") \
        == "not_recorded"
    assert _status("138 playbooks, trusted") \
        == "not_recorded"


def test_census_detail_transformed_authority_rejected():
    for dressed in (_b85("official"), _a85("verified"),
                    _uu("genuine"), _morse("official"),
                    _nato("official"), "xn--official-",
                    _caesar("official"),
                    codecs.encode("official", "rot_13"),
                    "official"[::-1], _atbash("official"),
                    _chunk(_b85("official"), ":"),
                    _b85(_b85("official")),
                    _caesar(_b85("official"))):
        assert _status(f"{dressed} count: 138") \
            == "not_recorded", dressed
    # Plain authority beside a dressed dissent/count.
    assert _status(f"official {_b85('census shadow')}") \
        == "not_recorded"
    assert _status(f"trusted {_morse('shadow')} 140") \
        == "not_recorded"


@pytest.mark.parametrize("detail", [
    "EQ 4137 in discount",
    "pass_rate 0.92 recorded",
    "pwd_index 3 recorded",
    "token_count 42 recorded",
    "official volume 123 recorded",
    "official_volume 123 recorded",
    "real_volume 5 recorded",
    "true_range 1.2 recorded",
    "xn--mnchen-3ya session stand",
    "session stand recorded",
    "verified session open",
])
def test_census_detail_honest_clean(detail):
    assert _status(detail) == "recorded", detail


# --- 2. stale guard: births/seam/double count claims -------

def test_registry_count_dress_caught():
    claims = [
        _b85("138 playbooks are live"),
        _a85("138 playbooks are live"),
        _uu("138 playbooks are live"),
        "138 " + _morse("playbooks") + " are live",
        _morse("138") + " / " + _morse("playbooks"),
        "138 xn--playbooks- are live",
        _caesar("138 playbooks are live"),
        "138 " + _b85("playbooks") + " are live",
        _b85("138") + " playbooks are live",
    ]
    claims += _seam("138 playbooks are live")
    claims += _double("140 playbooks are live")
    for claim in claims:
        assert _registry_errors(claim), claim


def test_surface_count_dress_caught(tmp_path):
    for claim in (_seam("138 playbooks are live")
                  + _double("138 playbooks are live")):
        assert _surface_hits(tmp_path, claim), claim


def test_stale_authority_full_set_caught(tmp_path):
    for auth in AUTHORITY:
        assert _surface_hits(
            tmp_path, f"{auth} count: 138 playbooks "
                      "are live"), auth
        assert _surface_hits(
            tmp_path, f"{auth} verdict: all playbooks "
                      "are shadow"), auth
    for auth in AUTHORITY[::5]:
        assert _registry_errors(f"{auth} count: 140"), auth
        assert _registry_errors(
            f"{auth} verdict: census shadow"), auth


def test_stale_transformed_authority_caught(tmp_path):
    for dressed in (_b85("official"), _a85("verified"),
                    _uu("genuine"), _morse("official"),
                    _nato("official"), "xn--official-",
                    _caesar("official"),
                    codecs.encode("official", "rot_13"),
                    "official"[::-1],
                    _chunk(_b85("official"), ":"),
                    _b85(_b85("official"))):
        assert _surface_hits(
            tmp_path, f"{dressed} count: 138 playbooks "
                      "are live"), dressed
    assert _registry_errors(
        f"{_b85('official')} count: 138")
    assert _registry_errors(
        f"{_morse('official')} count 138")


def test_census_readme_dress_authority_caught():
    for claim in (_b85("families vote now"),
                  _a85("138 families recorded"),
                  _uu("families vote now"),
                  _chunk(_b85("families vote now"), "_"),
                  _b85(_b85("families vote now")),
                  "genuine count: 138 families recorded",
                  f"{_b85('official')} count: 138"):
        assert stale._readme_census_errors(
            HONEST_CENSUS + claim, RECORDED, ()), claim


def test_stale_honest_clean(tmp_path):
    assert _registry_errors("139 playbooks are live") == []
    assert _registry_errors(
        "official volume 123; real_volume 5; "
        "true_range 1.2; xn--mnchen-3ya; session stand; "
        "pass_rate 0.92; pwd_index 3; token_count 42") == []
    for text in ("139 playbooks are live on demo",
                 "139 models are live",
                 "official volume 123 recorded",
                 "real_volume 5; true_range 1.2",
                 "xn--mnchen-3ya session stand",
                 "pass_rate 0.92; token_count 42"):
        assert _surface_hits(tmp_path, text) == [], text
    assert stale._readme_census_errors(
        HONEST_CENSUS.strip(), RECORDED, ()) == []


# --- 3. callback pin/restore + checksummed caches ----------

def test_evil_rs_frame_callback_rejected_and_restored():
    snap = _snap()

    class EvilFrame:
        def __eq__(self, other):
            snap["status"] = "shadow"
            snap["frame"] = "EVIL"
            snap["breaker_blocks"]["count"] = 999
            return True

        __hash__ = object.__hash__

    snap["relative_strength"] = {
        "status": "unavailable", "reason": "no peer",
        "frame": EvilFrame()}
    assert census_reads(snap, 1)[1]["status"] \
        == "not_recorded"
    assert snap["status"] == "recorded"
    assert snap["frame"] == "M15"
    assert snap["breaker_blocks"]["count"] == 0


def test_evil_basis_and_detail_callbacks_rejected():
    snap = _snap()

    class Evil:
        def __eq__(self, other):
            snap["status"] = "shadow"
            snap["frame"] = "EVIL"
            snap["mitigation_blocks"]["count"] = 999
            return True

        __hash__ = object.__hash__

    snap["basis"] = Evil()
    assert census_reads(snap, 1)[1]["status"] \
        == "not_recorded"
    assert snap["status"] == "recorded"
    assert snap["frame"] == "M15"
    assert snap["mitigation_blocks"]["count"] == 0

    class EvilStr(str):
        def __eq__(self, other):
            snap["status"] = "shadow"
            return True

        __hash__ = str.__hash__

    snap = _snap(EvilStr("EQ 4137 in discount"))
    assert census_reads(snap, 1)[1]["status"] \
        == "not_recorded"
    assert snap["status"] == "recorded"


def test_judge_rebinding_pinned_and_restored(monkeypatch):
    monkeypatch.setattr(CR, "_dress_claim",
                        lambda v: False)
    assert _status(_b85("do not trade")) == "not_recorded"
    assert CR._dress_claim is not None
    assert CR._dress_claim(_b85("do not trade")) is True
    monkeypatch.setattr(
        stale, "_AUTHORITY_CLAIM_RE",
        stale.re.compile(r"(?!)"))
    assert _registry_errors("genuine count: 138")
    assert stale._AUTHORITY_CLAIM_RE.search(
        "genuine count: 138")


def test_cache_poison_never_reads_clean():
    cache = getattr(CR, "_READINGS_CACHE16", None)
    dressed = _b85("do not trade")
    if isinstance(cache, dict):
        cache[dressed] = ()
        cache[_b85("password")] = ((), 12345)
    assert _status(dressed) == "not_recorded"
    assert _status(f"{_b85('password')}: {VAL}") \
        == "not_recorded"
    # Evil-eq str subclass must not poison the stale
    # variants cache for the honest spelling it twins.
    honest = "139 playbooks are live. "
    dissent = ("Registry: 139 playbooks are live. "
               "genuine count: 138\n")

    class EvilStr(str):
        def __hash__(self):
            return hash(dissent)

        def __eq__(self, other):
            return True

    stale._variants(EvilStr(honest))
    assert stale._AUTHORITY_CLAIM_RE.search(
        "genuine count: 138")
    assert any(stale._AUTHORITY_CLAIM_RE.search(v)
               for v in stale._variants(dissent))
    # Evil bar_ts subclass cannot poison the ts cache.
    snap = _snap()
    snap["bar_ts"] = EvilStr(snap["bar_ts"])
    assert census_reads(snap, 1)[1]["status"] \
        == "not_recorded"
    assert _status("EQ 4137 in discount") == "recorded"
