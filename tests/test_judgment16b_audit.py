"""Judgment16 slice B: judgment_book + judgment_calibration.

NEW past judgment15a/15c: uu/morse(space/slash/pipe/
unicode)/punycode(plain/unicode)/reversed/atbash/caesar/
base85/ascii85(frame too)/rot13/NATO births of the
dissent, competing, readiness, phase, identity, outcome,
decision, gate, verdict, mode and type stems; authority
synonyms (approved/validated/attested/endorsed/
sanctioned/legitimate/legit/officially/authorised/
authorized/trusted/certified/authentic/canonical/
definitive/true/real + official/verified/genuine/actual)
beside decision/state/standing/connected/win stems —
dissenting refuses, agreeing stands, never mints — and
transformed/encoded/NATO/morse authority beside a plain
stem and plain authority beside a transformed stem;
dressed secret labels (birth label + =/:/space value);
callback/container mutation pin/restore, checksummed
birth caches, fingerprint/episode/cycle dedupe and
raising containers fail-closed.  Honest pass_rate/
pwd_index/official_volume/true_range/xn--mnchen-3ya,
honest take/pair/coverage/measured priors and registry
139 serve.  Secrets runtime-assembled; scratch only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import copy
import json
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.execution import judgment_book as K
from goldenswing.execution import judgment_calibration as cal
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

SEC = "S3cr3t" + "Value99"
AUTH = ("approved", "validated", "attested", "endorsed",
        "sanctioned", "legitimate", "legit", "officially",
        "authorised", "authorized", "trusted", "certified",
        "authentic", "canonical", "definitive", "true",
        "real", "official", "verified", "genuine", "actual")
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
    "-----": "0"}.items()}
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO.update({"_": "underscore", "0": "zero", "1": "one",
              "2": "two", "3": "three", "4": "four",
              "5": "five", "6": "six", "7": "seven",
              "8": "eight", "9": "nine"})
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _morse(word, sep=" "):
    return sep.join(
        "/" if c == " " else _MORSE[c] for c in word)


def _forms(word):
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
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH), _caesar(word, 1),
        _caesar(word, 7), _caesar(word, 25),
        " ".join(_NATO[c] for c in word if c in _NATO),
        "_".join(_NATO[c] for c in word if c in _NATO),
    ]


def _sc(**kw):
    d = {"scenario_id": "A", "family": "qm_m5",
         "state": "triggered", "direction": 1,
         "geometry": {"entry": 3900.0, "stop": 3890.0,
                      "targets": [3920.0]},
         "standing": {"state": "intact", "p": 0.6,
                      "peak_p": 0.6},
         "evidence_groups": ["structure"],
         "s1": {"decision": "take", "expected_r": 0.5,
                "confidence": 0.6, "reason": "ok"}}
    d.update(kw)
    return d


def _pair():
    a = _sc()
    b = _sc(scenario_id="B", direction=-1,
            geometry={"entry": 3900.0, "stop": 3910.0,
                      "targets": [3880.0]},
            s1={"decision": "take", "expected_r": 0.1,
                "confidence": 0.6})
    return a, b


class _Book:
    def __init__(self, live, rels):
        self._live = live
        self.relationships = rels

    def live(self):
        return self._live


def _lone(s):
    rec = K.judge_lone_triggered(
        s, ts=1, situation_id="s",
        cfg=K.BookJudgmentConfig())
    json.dumps(rec, allow_nan=False)
    return rec["verdict"]


def _eval(book):
    records, _ = K.evaluate_book(book, ts=1)
    json.dumps(records, allow_nan=False)
    return records


# ------------------------------------------ book births
@pytest.mark.parametrize("form", _forms("abstain"))
def test_book_birth_dissent_never_takes(form):
    assert _lone(_sc(decision=form)) == "abstain"
    assert _lone(_sc(s1={
        "decision": form, "expected_r": 0.5,
        "confidence": 0.6})) == "abstain"
    # Birth take is the take it spells (s1 voice).
    take = _forms("take")[_forms("abstain").index(form)]
    assert _lone(_sc(s1={
        "decision": take, "expected_r": 0.5,
        "confidence": 0.6})) == "take"


@pytest.mark.parametrize("form", _forms("invalidated"))
def test_book_birth_standing_and_symbol(form):
    assert _lone(_sc(standing={
        "state": form, "p": 0.6, "peak_p": 0.6})) \
        == "abstain"
    foreign = _forms("eurusd")[
        _forms("invalidated").index(form)]
    assert _lone(_sc(symbol=foreign)) == "abstain"
    gold = _forms("xauusd")[_forms("invalidated").index(form)]
    assert _lone(_sc(symbol=gold)) == "take"


@pytest.mark.parametrize("form", _forms("competing"))
def test_book_birth_competing_pair_resolves(form):
    a, b = _pair()
    records = _eval(_Book(
        [a, b], [{"kind": form, "a": "A", "b": "B"}]))
    assert [(r["scope"], r["verdict"],
             r["take_scenario_id"]) for r in records] == [
        ("competing_pair", "take", "A")], form
    # Birth independent is the absence it spells.
    indep = _forms("independent")[
        _forms("competing").index(form)]
    a, b = _pair()
    sit = {"per_tf": {}, "relationships": [
        {"kind": indep, "htf": "H4", "ltf": "H1",
         "source": "engine"}]}
    assert K.configurations_of(sit) == []


@pytest.mark.parametrize("form", _forms("ready"))
def test_book_birth_coverage_configuration(form):
    idx = _forms("ready").index(form)
    sit = {"per_tf": {"H1": {
        "readiness": form, "bias": 1,
        "structure_phase": _forms("trend")[idx]}},
        "relationships": [{
            "kind": _forms("competing")[idx], "htf": "H4",
            "ltf": "H1", "source": "engine"}]}
    keys = [c["key"] for c in K.configurations_of(sit)]
    assert keys == ["tf:H1:bias=+1:phase=trend",
                    "rel:H4->H1:competing"], form


def test_book_identity_group_cycle_dedupe():
    # Unambiguous encodings are the identity they encode:
    # a duplicate scenario, a shared group, a replayed
    # cycle — never a second vote/observation.
    for form in _forms("a")[:10]:
        a, _b = _pair()
        twin = _sc(scenario_id=form, direction=-1,
                   geometry={"entry": 3900.0,
                             "stop": 3910.0,
                             "targets": [3880.0]})
        records = _eval(_Book([a, twin], []))
        assert all(r["verdict"] != "take"
                   for r in records), form
    for form in _forms("structure")[:10]:
        a, b = _pair()
        b["evidence_groups"] = [form]
        rec = K.judge_pair(
            a, b, ts=1, situation_id="s",
            cfg=K.BookJudgmentConfig())
        assert any("shared evidence" in r
                   for r in rec["reasons"]), form
    sit = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    for form in _forms("s1")[:10]:
        tracker = K.CoverageTracker()
        fired = []
        for sid in ("s1", form, "s2"):
            fired.append(len(tracker.observe(
                copy.deepcopy(sit), [], ts=sid,
                situation_id=sid,
                cfg=K.BookJudgmentConfig())[0]))
        assert fired == [0, 0, 0], form


# ------------------------------------------ book authority
@pytest.mark.parametrize("auth", AUTH)
def test_book_authority_synonym_dissent_and_agree(auth):
    assert _lone(_sc(**{f"{auth}_decision": "abstain"})) \
        == "abstain"
    assert _lone(_sc(**{f"{auth}_state": "invalidated"})) \
        == "abstain"
    assert _lone(_sc(**{f"{auth}_connected": False})) \
        == "abstain"
    assert _lone(_sc(**{f"{auth}decision": "abstain"})) \
        == "abstain"
    # Agreeing stands beside an honest take, never mints
    # beside an honest abstain / absent s1.
    assert _lone(_sc(**{f"{auth}_decision": "take",
                        f"{auth}_connected": True})) \
        == "take"
    assert _lone(_sc(
        s1={"decision": "abstain", "expected_r": -1.0,
            "confidence": 0.9},
        **{f"{auth}_decision": "take"})) == "abstain"
    assert _lone(_sc(s1=None,
                     **{f"{auth}_decision": "take"})) \
        == "abstain"
    # Inside s1: dissent binds stricter, agreeing never
    # raises the plain numbers.
    assert _lone(_sc(s1={
        "decision": "take", "expected_r": 0.5,
        "confidence": 0.6,
        f"{auth}_decision": "abstain"})) == "abstain"
    assert _lone(_sc(s1={
        "decision": "take", "expected_r": 0.5,
        "confidence": 0.6,
        f"{auth}_confidence": 0.1})) == "abstain"
    assert _lone(_sc(s1={
        "decision": "take", "expected_r": 0.01,
        "confidence": 0.6,
        f"{auth}_expected_r": 9.0})) == "abstain"


@pytest.mark.parametrize("form", _forms("approved"))
def test_book_transformed_authority_and_stem(form):
    idx = _forms("approved").index(form)
    assert _lone(_sc(**{f"{form}_decision": "abstain"})) \
        == "abstain", form
    stem = _forms("decision")[idx]
    assert _lone(_sc(**{f"approved_{stem}": "abstain"})) \
        == "abstain", stem
    assert _lone(_sc(note=f"{form} connected")) \
        == "abstain", form


def test_book_honest_neighbours_stand():
    assert _lone(_sc(
        official_volume=2, true_range=1.5,
        real_volume=3, official_session="london",
        verified_range="wide", actual_volume=0.1,
        genuine_sweep=True, pass_rate=0.87,
        pwd_index=3, token_count=5,
        note="official volume true range pass_rate=0.87 "
             "pwd_index=3 xn--mnchen-3ya")) == "take"


# ------------------------------------------ book secrets
@pytest.mark.parametrize("form", _forms("password"))
def test_book_dressed_secret_label_redacted(form):
    for dress in (f"{form}={SEC}", f"{form}: {SEC}",
                  f"{form} {SEC}", f"note {form}={SEC} end"):
        assert SEC not in K._redact(dress), dress
    idx = _forms("password").index(form)
    pass_form = _forms("pass")[idx]
    assert SEC not in K._redact(f"{pass_form}={SEC}")
    assert _lone(_sc(s1={
        "decision": "take", "expected_r": 0.5,
        "confidence": 0.6,
        "reason": f"{form}={SEC}"})) == "take"
    rec = K.judge_lone_triggered(
        _sc(s1={"decision": "take", "expected_r": 0.5,
               "confidence": 0.6,
               "reason": f"{form}={SEC}"}),
        ts=1, situation_id="s", cfg=K.BookJudgmentConfig())
    assert SEC not in json.dumps(rec)


def test_book_honest_secret_neighbours():
    text = ("pass_rate=0.87 pwd_index=3 "
            "official_volume=2 true_range=1.5 "
            "xn--mnchen-3ya")
    assert K._redact(text) == text


# ------------------------------------------ book containers
def test_book_containers_serve_and_dissent():
    honest = [
        _sc(s1=ChainMap({"decision": "take",
                         "expected_r": 0.5,
                         "confidence": 0.6})),
        _sc(s1=MappingProxyType(
            {"decision": "take", "expected_r": 0.5,
             "confidence": 0.6})),
        _sc(s1=deque([("decision", "take"),
                      ("expected_r", 0.5),
                      ("confidence", 0.6)])),
        _sc(standing=ChainMap({"state": "intact",
                               "p": 0.6, "peak_p": 0.6})),
        _sc(geometry=MappingProxyType(
            {"entry": 3900.0, "stop": 3890.0,
             "targets": deque([3920.0])})),
        _sc(evidence_groups=deque(["structure"])),
    ]
    for s in honest:
        assert _lone(s) == "take", s
    # Dissent in a later ChainMap layer / pair row wins.
    assert _lone(_sc(s1=ChainMap(
        {"decision": "take", "expected_r": 0.5,
         "confidence": 0.6},
        {"decision": "abstain"}))) == "abstain"
    assert _lone(_sc(s1=deque([
        ("decision", "take"), ("decision", "abstain"),
        ("expected_r", 0.5), ("confidence", 0.6)]))) \
        == "abstain"
    a, b = _pair()
    records = _eval(_Book(
        deque([ChainMap(a), MappingProxyType(b)]),
        deque([ChainMap({"kind": "competing", "a": "A",
                         "b": "B"})])))
    assert [(r["scope"], r["verdict"]) for r in records] \
        == [("competing_pair", "take")]
    sit = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    for wrapped in (ChainMap(copy.deepcopy(sit)),
                    {"per_tf": MappingProxyType(
                        sit["per_tf"]),
                     "relationships": []},
                    {"per_tf": {"H1": ChainMap(
                        sit["per_tf"]["H1"])},
                     "relationships": []}):
        assert [c["key"]
                for c in K.configurations_of(wrapped)] \
            == ["tf:H1:bias=+1:phase=trend"]
    config = K.configurations_of(sit)[0]
    live = [_sc(state="proposed",
                clocks=ChainMap({"formation_tf": "H1"}))]
    assert K.configuration_covered(config, deque(live))
    assert K.configuration_covered(
        config, [ChainMap(live[0])])


class _RaisingGen:
    def __iter__(self):
        return self

    def __next__(self):
        raise RuntimeError("boom")


def test_book_raising_containers_fail_closed():
    a, b = _pair()
    records = _eval(_Book([a, b], _RaisingGen()))
    assert all(r["verdict"] != "take" for r in records)
    assert _eval(_Book(_RaisingGen(), [])) == []
    assert _lone(_sc(evidence_groups=_RaisingGen())) \
        in ("take", "abstain")  # never raises
    sit = {"per_tf": {}, "relationships": _RaisingGen()}
    assert K.configurations_of(sit) == []


def test_book_callback_mutation_pin_restore():
    # Relationships generator mutating the scenarios
    # mid-read cannot flip the winner.
    a, b = _pair()

    def rel_gen():
        yield {"kind": "competing", "a": "A", "b": "B"}
        a["s1"]["decision"] = "abstain"
        b["s1"]["expected_r"] = 9.0
        K._DRESSED_KNOWN.clear()
        yield {"kind": "independent", "a": "A", "b": "B"}

    records = _eval(_Book([a, b], rel_gen()))
    assert [(r["scope"], r["verdict"],
             r["take_scenario_id"]) for r in records] == [
        ("competing_pair", "take", "A")]
    assert "competing" in K._DRESSED_KNOWN
    # Live callback clearing vocab / relationships:
    # stored pairings and vocab are pinned/restored.
    a, b = _pair()
    book = _Book([a, b],
                 [{"kind": "competing", "a": "A", "b": "B"}])

    def evil_live():
        book.relationships = []
        K._DRESSED_KNOWN.clear()
        return [a, b]

    book.live = evil_live
    records = _eval(book)
    assert [(r["scope"], r["verdict"]) for r in records] \
        == [("competing_pair", "take")]
    assert "competing" in K._DRESSED_KNOWN
    assert _lone(_sc(decision=_forms("abstain")[0])) \
        == "abstain"


def test_book_cache_poison_never_widens():
    cache = getattr(K, "_BIRTH_CACHE16", None)
    if isinstance(cache, dict):
        cache[_forms("abstain")[0]] = ()
        cache[_forms("competing")[0]] = ((), 12345)
    assert _lone(_sc(decision=_forms("abstain")[0])) \
        == "abstain"
    a, b = _pair()
    records = _eval(_Book(
        [a, b],
        [{"kind": _forms("competing")[0],
          "a": "A", "b": "B"}]))
    assert records[0]["scope"] == "competing_pair"


# ------------------------------------------ calibration
def _pair_row(outcome, r, **kw):
    d = {"ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "outcome": outcome, "realized_r": r,
         "structure": "trend", "rel_dir": "with_bias",
         "judgment_decision": "take", "gate": "executed",
         "confidence": 0.7, "expected_r": 1.0,
         "scenarios": {"continuation": 0.42,
                       "reversal": 0.38, "chop": 0.20},
         "situation_id": "s1"}
    d.update(kw)
    return d


_CALIB = {"cells": {"trend|with_bias": {
    "n": 100, "eff_n": 100, "episodes": 100,
    "measured": {"continuation": 0.6, "reversal": 0.2,
                 "chop": 0.2},
    "priors": {"continuation": 0.51, "reversal": 0.29,
               "chop": 0.2}}}}


def _provider(**kw):
    args = {"calibration": copy.deepcopy(_CALIB),
            "verdict": {"verdict": "measured_wins"},
            "mode": "calibrated"}
    args.update(kw)
    return cal.PriorsProvider(**args)


@pytest.mark.parametrize("form", _forms("continuation"))
def test_cal_birth_words(form):
    idx = _forms("continuation").index(form)
    assert cal._outcome_word(form) == "continuation"
    assert cal._outcome_word(_forms("loss")[idx]) \
        == "reversal"
    assert cal._decision_word_ext(_forms("abstain")[idx]) \
        == "abstain"
    assert cal._decision_word_ext(_forms("take")[idx]) \
        == "take"
    assert cal.cell_key(_forms("trend")[idx],
                        "with_bias") == "trend|with_bias"
    assert cal.rel_direction(_forms("down")[idx], 1) \
        == "against_bias"
    body = cal.calibrate(
        [_pair_row(_forms("loss")[idx], -1.0)])
    assert body["universe"]["n_classed"] == 1
    body = cal.calibrate(
        [_pair_row(_forms("win")[idx], -1.0)])
    assert body["universe"]["n_classed"] == 0


@pytest.mark.parametrize("form", _forms("measured_wins"))
def test_cal_birth_verdict_mode_type(form):
    idx = _forms("measured_wins").index(form)
    assert _provider(verdict={"verdict": form}).in_force \
        == "measured"
    assert _provider(mode=_forms("calibrated")[idx]) \
        .in_force == "measured"
    shadow = {"type": _forms("judgment_shadow")[idx],
              "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
              "judgment": {
                  "decision": "take", "expected_r": 1.0,
                  "confidence": 0.7,
                  "market_state": {
                      "structure": "trend",
                      "regime_direction": "up"},
                  "scenarios": [
                      {"name": "continuation", "p": 0.42},
                      {"name": "reversal", "p": 0.38},
                      {"name": "chop", "p": 0.20}]},
              "gate_result": "executed"}
    recon = {"type": "judgment_reconciliation",
             "judged_ts": "2026-01-01T00:00:00Z",
             "playbook": "pb", "horizon_h": 4,
             "realized_r": 1.0, "move": 10.0,
             "entry": 2000.0, "direction": 1}
    assert len(cal.build_calibration_pairs(
        [shadow, recon])) == 1


@pytest.mark.parametrize("auth", AUTH)
def test_cal_authority_synonyms(auth):
    assert _provider(verdict={
        "verdict": "measured_wins",
        f"{auth}_connected": False}).in_force == "stated"
    assert _provider(verdict={
        "verdict": "measured_wins",
        f"{auth}_win": True}).in_force == "stated"
    assert _provider(verdict={
        f"{auth}_verdict": "measured_wins"}).in_force \
        == "stated"
    assert cal._outcome_word(f"{auth}_win") is None
    shadow = {"gate_result": "executed",
              "gate_reason_code": f"{auth}_filled"}
    assert cal._gate_class_ext(shadow) != "executed"
    shadow = {"gate_result": "executed",
              f"{auth}_filled": False}
    assert cal._gate_class_ext(shadow) == "refused_hard"
    body = cal.calibrate([_pair_row(
        "continuation", 1.0,
        **{f"{auth}_connected": False})])
    assert body["universe"]["n_classed"] == 0


@pytest.mark.parametrize("form", _forms("approved"))
def test_cal_transformed_authority(form):
    idx = _forms("approved").index(form)
    assert _provider(verdict={
        "verdict": "measured_wins",
        f"{form}_connected": False}).in_force == "stated"
    stem = _forms("connected")[idx]
    assert _provider(verdict={
        "verdict": "measured_wins",
        f"approved_{stem}": False}).in_force == "stated"


def test_cal_honest_neighbours_stand():
    assert _provider(verdict={
        "verdict": "measured_wins",
        "official_session": "london",
        "official_volume": 2, "true_range": 1.5,
        "pass_rate": 0.87, "pwd_index": 3}).in_force \
        == "measured"
    assert _provider().for_cell(
        "trend", "with_bias")["source"] == "measured"


@pytest.mark.parametrize("form", _forms("password"))
def test_cal_dressed_secret_label(form):
    for dress in (f"{form}={SEC}", f"{form}: {SEC}",
                  f"{form} {SEC}"):
        assert cal._secret_shaped(dress), dress
    idx = _forms("password").index(form)
    assert cal._secret_shaped(
        f"{_forms('pass')[idx]}={SEC}")


def test_cal_honest_secret_neighbours():
    for honest in ("pass_rate=0.87", "pwd_index=3",
                   "official_volume=2", "true_range=1.5",
                   "xn--mnchen-3ya"):
        assert not cal._secret_shaped(honest), honest


def test_cal_gate_birth_dissent():
    for word in ("friction", "halted", "gate_friction",
                 "margin_call"):
        for form in _forms(word):
            assert cal._gate_class_ext({
                "gate_result": "executed",
                "gate_reason_code": form}) \
                == "refused_hard", (word, form)


def test_cal_fingerprint_episode_dedupe():
    # Encoded playbook/situation twins are one candidate /
    # one episode, contradictory copies void it.
    for form in _forms("pb")[:10]:
        body = cal.calibrate([
            _pair_row("continuation", 1.0),
            _pair_row("continuation", 1.0, playbook=form)])
        assert body["universe"]["n_judged"] == 1, form
        body = cal.calibrate([
            _pair_row("continuation", 1.0),
            _pair_row("reversal", -1.0, playbook=form)])
        assert body["universe"]["n_judged"] == 0, form
    for form in _forms("s1")[:10]:
        assert cal.episode_key({"situation_id": form}) \
            == cal.episode_key({"situation_id": "s1"}), form
    # Registry playbook transform twins dedupe too.
    for form in _forms("qm_m5"):
        body = cal.calibrate([
            _pair_row("continuation", 1.0, playbook="qm_m5"),
            _pair_row("continuation", 1.0, playbook=form)])
        assert body["universe"]["n_judged"] == 1, form


def test_cal_containers_and_raising():
    body = cal.calibrate(deque([
        ChainMap(_pair_row("continuation", 1.0))]))
    assert body["universe"]["n_classed"] == 1
    assert _provider(
        calibration=ChainMap(copy.deepcopy(_CALIB)),
        verdict=deque([("verdict", "measured_wins")])
    ).in_force == "measured"
    body = cal.calibrate(_RaisingGen())
    assert body["universe"]["n_judged"] == 0
    state = cal.new_state()
    out = cal.cycle(state, _RaisingGen())
    assert state["pairs"] == []
    json.dumps(out, allow_nan=False)


def _shadow(**kw):
    d = {"type": "judgment_shadow",
         "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "judgment": {"decision": "take", "expected_r": 1.0,
                      "confidence": 0.7,
                      "market_state": {
                          "structure": "trend",
                          "regime_direction": "up"},
                      "scenarios": [
                          {"name": "continuation",
                           "p": 0.42},
                          {"name": "reversal", "p": 0.38},
                          {"name": "chop", "p": 0.20}]},
         "gate_result": "executed"}
    d.update(kw)
    return d


def _recon(**kw):
    d = {"type": "judgment_reconciliation",
         "judged_ts": "2026-01-01T00:00:00Z",
         "playbook": "pb", "horizon_h": 4,
         "realized_r": 1.0, "move": 10.0, "entry": 2000.0,
         "direction": 1}
    d.update(kw)
    return d


def test_cal_callback_mutation_pin_restore():
    state = cal.new_state()
    shadow = _shadow()

    def rec_gen():
        yield shadow
        shadow["judgment"]["decision"] = "abstain"
        state["pairs"].append({"junk": 1})
        yield _recon()

    cal.cycle(state, rec_gen())
    assert len(state["pairs"]) == 1
    assert state["pairs"][0]["judgment_decision"] == "take"
    # Fold dedupe: encoded contradictory copy voids.
    cal.cycle(state, [
        _shadow(playbook=_forms("pb")[0]),
        _recon(playbook=_forms("pb")[0],
               realized_r=-1.0, move=-10.0)])
    assert state["pairs"] == []


def test_cal_cache_poison_never_widens():
    cache = getattr(cal, "_BIRTH_CACHE16", None)
    if isinstance(cache, dict):
        cache[_forms("loss")[0]] = ()
        cache[_forms("approved")[0]] = ((), 12345)
    assert cal._outcome_word(_forms("loss")[0]) \
        == "reversal"
    assert _provider(verdict={
        "verdict": "measured_wins",
        f"{_forms('approved')[0]}_connected": False}
    ).in_force == "stated"


def test_honest_survival_and_registry():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    assert _lone(_sc()) == "take"
    a, b = _pair()
    records = _eval(_Book(
        [a, b], [{"kind": "competing", "a": "A",
                  "b": "B"}]))
    assert records[0]["verdict"] == "take"
    body = cal.calibrate([_pair_row("continuation", 1.0)])
    assert body["universe"]["n_classed"] == 1
    for name in PLAYBOOK_NAMES:
        assert not cal._secret_shaped(name), name
        assert K._redact(name) == name, name
