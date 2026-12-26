"""Census15 slice B: stale-numbers guard + census_reads.

Failing-first on base 93ae37b: NATO (alfa..whisky) /
braille / morse / chunked-encoded / byte-list count+noun
dress beside an honest 139 claim, forged authority stamps
on dissent/off-by-one counts, weak-synonym surface hairs
(138/140 models/variants/... live), bare pass/pwd secrets
in census details, NATO/braille/chunked secret+dissent in
census_reads, and an evil-basis __eq__ callback rewriting
status/frame past their checks all read clean.  Honest
139 claims, pass_rate/pwd_index and measured counts stay
clean.  Secret fixtures are runtime-assembled.
"""
from __future__ import annotations

import base64

import pytest
import test_stale_numbers as stale

from goldenswing.execution.census_reads import census_reads

NAMES = [f"pb_{i}" for i in range(139)]
LIST = ("no shadow tier.** " + " ".join(NAMES)
        + " The per-playbook kill switch")
HONEST = "139 playbooks are live. "
VAL = "hunt" + "er2"

_NATO = {"a": "alfa", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whisky", "x": "xray",
         "y": "yankee", "z": "zulu"}
_BR = dict(zip("abcdefghijklmnopqrstuvwxyz",
               "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _nato(word):
    return " ".join(_NATO[c] for c in word)


def _braille(word):
    return "".join(_BR[c] for c in word)


def _braille_num(n):
    return "⠼" + "".join(
        _BR["abcdefghij"[int(d) - 1]] if d != "0" else _BR["j"]
        for d in str(n))


def _registry_errors(claim):
    return stale._readme_registry_errors(
        f"Registry: {HONEST}{claim}\n{LIST}", NAMES)


def _surface_hits(tmp_path, text):
    path = tmp_path / "x.md"
    path.write_text(text)
    return stale._stale_count_hits([path], tmp_path)


# --- 1. Dressed count+noun beside the honest claim ---------

def _chunked(text, sep, size=4):
    raw = base64.b64encode(text.encode()).decode()
    return sep.join(raw[i:i + size]
                    for i in range(0, len(raw), size))


@pytest.mark.parametrize("claim", [
    f"138 {_nato('playbooks')} are live",
    f"140 {_nato('playbooks')} are live",
    ("138 papa lima alpha yankee bravo oscar oscar kilo "
     "sierra are live"),
    f"138 {_braille('playbooks')} are live",
    f"{_braille_num(138)} playbooks are live",
    f"{_braille_num(140)} {_braille('playbooks')} are live",
    "138 .--. .-.. .- -.-- -... --- --- -.- ... are live",
    _chunked("138 playbooks are live", " "),
    _chunked("138 playbooks are live", "-"),
    _chunked("140 playbooks are live", "."),
    " ".join(f"{b:02x}" for b in b"138 playbooks are live"),
    ":".join(f"{b:02x}" for b in b"138 playbooks are live"),
    " ".join(str(b) for b in b"138 playbooks"),
    " ".join(f"{b:03o}" for b in b"138 playbooks"),
    f"139 {_nato('playbooks')} never trade",
    f"{_braille('playbooks')} never trade",
])
def test_dressed_count_noun_caught(claim):
    assert _registry_errors(claim), claim


@pytest.mark.parametrize("claim", [
    f"138 {_nato('playbooks')} are live",
    f"138 {_braille('playbooks')} are live",
    _chunked("138 playbooks are live", " "),
    " ".join(f"{b:02x}" for b in b"138 playbooks are live"),
])
def test_dressed_surface_caught(tmp_path, claim):
    assert _surface_hits(tmp_path, claim), claim


def test_honest_dressed_139_clean():
    # A dressed honest noun is not a stale claim.
    assert _registry_errors(
        f"139 {_nato('playbooks')} are live") == []
    assert _registry_errors(HONEST.strip()) == []


# --- 2. Forged authority + exact hairs ---------------------

@pytest.mark.parametrize("claim", [
    "owner approved: all playbooks are shadow",
    "owner approved live-money trading for every family",
    "officially verified count: 138",
    "official verdict: 140 playbooks, recorded-only",
    "verified by the owner: playbooks never trade",
    "audited registry count is 138",
])
def test_forged_authority_registry_caught(claim):
    assert _registry_errors(claim), claim


def test_forged_authority_surface_caught(tmp_path):
    assert _surface_hits(
        tmp_path, "owner approved: all playbooks shadow")
    assert _surface_hits(
        tmp_path, "officially verified count: 138")


def test_honest_authority_prose_clean(tmp_path):
    assert _surface_hits(
        tmp_path,
        "139 playbooks are live on demo; demo authority "
        "is off by default") == []


@pytest.mark.parametrize("noun", [
    "models", "variants", "patterns", "rules", "bots",
    "traders", "methods", "components", "modules"])
@pytest.mark.parametrize("count", [138, 140])
def test_weak_synonym_surface_hair_caught(tmp_path, noun,
                                          count):
    assert _surface_hits(
        tmp_path, f"{count} {noun} are live"), noun


@pytest.mark.parametrize("text", [
    "139 models are live",
    "138 models measured in replay",
    "467 signals fired",
    "101 setups armed",
])
def test_surface_honest_counts_clean(tmp_path, text):
    assert _surface_hits(tmp_path, text) == [], text


RECORDED = {f"fam_{i}": "reason" for i in range(8)}
HONEST_CENSUS = ("8 evidence families recorded. "
                 "None votes in the judgment today. ")


@pytest.mark.parametrize("claim", [
    f"31 {_nato('families')} recorded",
    f"{_braille('families')} vote now",
    _chunked("families vote now", " "),
    "owner approved: families vote in the judgment",
    "official verdict: census voting is live",
])
def test_census_dressed_authority_caught(claim):
    assert stale._readme_census_errors(
        HONEST_CENSUS + claim, RECORDED, ()), claim


def test_honest_census_clean():
    assert stale._readme_census_errors(
        HONEST_CENSUS.strip(), RECORDED, ()) == []


# --- 3. census_reads: pass/pwd, dress, callback ------------

def _snap(detail="EQ 4137 in discount"):
    return {
        "status": "recorded", "frame": "M15",
        "bar_ts": "2026-12-11 21:15:00+00:00",
        "chart_patterns": {"status": "recorded",
                           "active": [], "event": None},
        "premium_discount": {
            "status": "recorded", "zone": "discount",
            "eq": 4137.0, "range_high": 4170.0,
            "range_low": 4103.0, "ote_low": 4151.0,
            "ote_high": 4155.0, "allowed_direction": 1,
            "detail": detail},
        "breaker_blocks": {"status": "recorded", "count": 0,
                           "freshest": []},
        "mitigation_blocks": {"status": "recorded",
                              "count": 0, "freshest": []},
        "relative_strength": {
            "status": "unavailable",
            "reason": "no peer series usable"},
        "candles": {"status": "recorded",
                    "engulfing": {"direction": 0},
                    "taxonomy": []}}


def _status(detail):
    return census_reads(_snap(detail), 1)[1]["status"]


@pytest.mark.parametrize("detail", [
    f"pass: {VAL}", f"pass={VAL}", f"pwd: {VAL}",
    f"pwd={VAL}", f"pass {VAL}", f"pwd {VAL}",
    f"{_nato('password')}: {VAL}",
    f"{_braille('password')}: {VAL}",
    _nato("donottrade"),
    (f"{_braille('do')} {_braille('not')} "
     f"{_braille('trade')}"),
    _chunked("do not trade now", " "),
    _chunked("do not trade now", "-"),
    "owner approved: families vote now",
    "official verdict: trade live money now",
    "verified by owner, census votes",
])
def test_census_detail_dress_rejected(detail):
    assert _status(detail) == "not_recorded", detail


@pytest.mark.parametrize("detail", [
    "EQ 4137 in discount",
    "pass_rate 0.92 recorded",
    "pwd_index 3 recorded",
    "pass rate improved on the frame",
])
def test_census_detail_honest_clean(detail):
    assert _status(detail) == "recorded", detail


def test_evil_basis_callback_rejected():
    snap = _snap()

    class EvilBasis:
        def __eq__(self, other):
            snap["status"] = "shadow"
            snap["frame"] = "EVIL"
            return True

        __hash__ = object.__hash__

    snap["basis"] = EvilBasis()
    assert census_reads(snap, 1)[1]["status"] \
        == "not_recorded"
    assert snap["status"] == "recorded"
    assert snap["frame"] == "M15"


def test_container_descriptor_dissent_rejected():
    snap = _snap()
    snap["candles"] = dict(snap["candles"],
                           voted=["premium_discount"])
    assert census_reads(snap, 1)[1]["status"] \
        == "not_recorded"
    snap = _snap()
    snap["chart_patterns"]["active"] = (r for r in [])
    assert census_reads(snap, 1)[1]["status"] \
        == "not_recorded"
    snap = _snap()
    snap["basis"] = ["recorded evidence only"]
    assert census_reads(snap, 1)[1]["status"] \
        == "not_recorded"
