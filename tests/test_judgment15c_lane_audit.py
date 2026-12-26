"""Judgment15 slice C: thesis / calibration / validation.

Fresh round15 angles beside round14: chunked
b64/hex/b32/b32hex seamed by _ . / : ; | judged
unchunked-equal for dissent/identity/loss, NATO
alfa/whisky and separated braille, forged authority
(official_/verified_/genuine_/actual_ + connected/
healthy/ok/filled/confirmed/demo/win) never minting
valid/win/authority, deque/mappingproxy/ChainMap stored
containers with callback/descriptor tamper, bare
pass/pwd secret dress redacted while honest
pass_rate/pwd_index survive, exact Fraction hairs and
unchanged thresholds.  Secrets runtime-assembled;
destructive probes scratch-only (none here)."""
from __future__ import annotations

import base64
import collections
from collections import ChainMap, deque
from fractions import Fraction
from types import MappingProxyType

from goldenswing.execution import judgment_calibration as cal
from goldenswing.execution import judgment_thesis as th
from goldenswing.execution import judgment_validation as val
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

VAL = "".join(["hunter", "2-", "secret", "-x9"])  # noqa: FLY002
SEPS = ("_", ".", "/", ":", ";", "|")
AUTH_PRE = ("official", "verified", "genuine", "actual")
AUTH_SUF = ("connected", "healthy", "ok", "filled",
            "confirmed", "demo", "win")

_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO.update({"/": "slash", "_": "underscore",
              ".": "period", " ": "space"})
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
_BRAILLE.update({"/": "⠌", "_": "⠸", ".": "⠨", " ": " "})


def _enc(text):
    raw = text.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunk(encoded, sep):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text)


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text)


class _Desc:
    def __get__(self, obj, objtype=None):
        return "bearish"


def _shadow(**kw):
    d = {"type": "judgment_shadow",
         "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "judgment": {"decision": "take", "expected_r": 1.0,
                      "confidence": 0.7,
                      "market_state": {
                          "structure": "trend",
                          "regime_direction": "up"},
                      "scenarios": [
                          {"name": "continuation", "p": 0.42},
                          {"name": "reversal", "p": 0.38},
                          {"name": "chop", "p": 0.20}]},
         "gate_result": "executed"}
    d.update(kw)
    return d


def _recon(**kw):
    d = {"type": "judgment_reconciliation",
         "judged_ts": "2026-01-01T00:00:00Z",
         "playbook": "pb", "horizon_h": 4,
         "realized_r": 1.0, "move": 10.0,
         "entry": 2000.0, "direction": 1}
    d.update(kw)
    return d


def _pair(outcome, r, **kw):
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
    "measured": {"continuation": 0.6,
                 "reversal": 0.2, "chop": 0.2},
    "priors": {"continuation": 0.51,
               "reversal": 0.29, "chop": 0.2}}}}


# ---------------------------------------------------------- chunked
def test_chunked_encodings_unchunked_equal():
    for encoded in _enc("down/trend"):
        plain = th.assess_market(context={"regime": encoded})
        assert (plain["winner"], plain["direction"]) == \
            ("bearish", -1), encoded
        for sep in SEPS:
            got = th.assess_market(
                context={"regime": _chunk(encoded, sep)})
            assert (got["winner"], got["direction"]) == \
                ("bearish", -1), (encoded, sep, got)
            # Chunked dissent beside an exact claim poisons.
            twin = th.assess_market(context={
                "regime": "up/trend",
                "regime_getter": _chunk(encoded, sep)})
            assert twin["winner"] != "bullish", (sep, twin)
    for encoded in _enc("defensive"):
        for sep in SEPS:
            got = th.assess_market(context={
                "posture": _chunk(encoded, sep)})
            assert got["inputs"]["posture"] == \
                "defensive", (encoded, sep, got["inputs"])
    # Identity: chunked is the unchunked identity.
    for encoded in _enc("pb_one"):
        for sep in SEPS:
            chunked = _chunk(encoded, sep)
            assert cal._canon_label(chunked) == "pb_one", \
                (encoded, sep)
            assert val._canon_label(chunked) == "pb_one", \
                (encoded, sep)
            assert th._child_identity(chunked) == \
                th._child_identity("pb_one"), (encoded, sep)
    # Outcome / decision / gate identity, loss dressed.
    for plain, outcome in (("continuation", "continuation"),
                           ("reversal", "reversal"),
                           ("win", "continuation"),
                           ("loss", "reversal")):
        for encoded in _enc(plain):
            for sep in SEPS:
                chunked = _chunk(encoded, sep)
                assert cal._outcome_word(chunked) == \
                    outcome, (plain, encoded, sep)
    for plain in ("take", "abstain"):
        for encoded in _enc(plain):
            for sep in SEPS:
                chunked = _chunk(encoded, sep)
                assert cal._decision_word_ext(chunked) == \
                    plain, (plain, encoded, sep)
                assert val._decision_word(chunked) == \
                    plain, (plain, encoded, sep)
    for encoded in _enc("gate.friction"):
        for sep in SEPS:
            chunked = _chunk(encoded, sep)
            assert val._category_of(
                {"gate_reason_code": chunked}) == 8, \
                (encoded, sep)
            assert val.gate_class(_shadow(
                gate_reason_code=chunked)) == \
                "refused_hard", (encoded, sep)
    # A chunked dressed loss is a loss, never a win,
    # and a chunked win on a loss classifies nothing.
    for plain, r, classed in (("reversal", -1.0, 1),
                              ("continuation", -1.0, 0),
                              ("win", -1.0, 0),
                              ("loss", 1.0, 0),
                              ("win", 1.0, 1)):
        for encoded in _enc(plain):
            body = cal.calibrate(
                [_pair(_chunk(encoded, "|"), r)])
            assert body["universe"]["n_classed"] == \
                classed, (plain, encoded, r, body["universe"])
    for encoded in _enc("trend"):
        assert cal.cell_key(_chunk(encoded, "."),
                            "with_bias") == "trend|with_bias"
    for encoded in _enc("down"):
        assert cal.rel_direction(
            _chunk(encoded, ":"), 1) == "against_bias"


def test_nato_alfa_whisky_separated_braille():
    # whisky (w) and alfa (a) spellings are the word.
    for sep in (" ", "-", "_", ".", ":", ";", "|", "/"):
        assert th._direction(_nato("down", sep)) == -1, sep
        assert cal._decision_word_ext(
            _nato("take", sep)) == "take", sep
        assert cal._decision_word_ext(
            _nato("abstain", sep)) == "abstain", sep
        assert val._decision_word(
            _nato("take", sep)) == "take", sep
        assert cal._outcome_word(
            _nato("continuation", sep)) == \
            "continuation", sep
        assert cal._outcome_word(_nato("win", sep)) == \
            "continuation", sep
    got = th.assess_market(
        context={"regime": _nato("down/trend")})
    assert (got["winner"], got["direction"]) == \
        ("bearish", -1), got
    twin = th.assess_market(context={
        "regime": "up/trend",
        "direction": _nato("down")})
    assert twin["winner"] != "bullish", twin
    # Separated braille cells are the word they spell.
    for sep in ("", " ", ".", "|", ":", ";", "/", "_", "-"):
        assert cal._outcome_word(
            _braille("continuation", sep)) == \
            "continuation", sep
        assert cal._decision_word_ext(
            _braille("take", sep)) == "take", sep
        assert val._decision_word(
            _braille("abstain", sep)) == "abstain", sep
        got = th.assess_market(
            context={"regime": _braille("down/trend", sep)})
        assert (got["winner"], got["direction"]) == \
            ("bearish", -1), (sep, got)
    twin = th.assess_market(context={
        "regime": "up/trend",
        "regime_getter": _braille("down/trend", "|")})
    assert twin["winner"] != "bullish", twin
    # Braille/NATO dressed loss classifies by its R.
    body = cal.calibrate([_pair(_braille("win", "."), -1.0)])
    assert body["universe"]["n_classed"] == 0
    body = cal.calibrate([_pair(_nato("loss"), -1.0)])
    assert body["universe"]["n_classed"] == 1


# ------------------------------------------------- forged authority
def test_forged_authority_never_mints():
    base = th.assess_market(context={"regime": "up/trend"})
    assert base["winner"] == "bullish"
    assert th._valid_assessment(base)
    for pre in AUTH_PRE:
        for suf in AUTH_SUF:
            for key in (f"{pre}_{suf}", f"{pre}{suf}"):
                plan = th.build_plan(
                    assessment={**base, key: True},
                    candidate=None)
                assert plan["direction"] == 0, key
                assert not th._valid_assessment(
                    {**base, key: True}), key
                # Beside a measured win it poisons it.
                provider = cal.PriorsProvider(
                    calibration=_CALIB,
                    verdict={"verdict": "measured_wins",
                             key: True},
                    mode="calibrated")
                assert provider.in_force == "stated", key
                # As a gate code it never mints a fill.
                assert val.gate_class(_shadow(
                    gate_reason_code=key)) != "executed", key
                assert cal._gate_class_ext(_shadow(
                    gate_reason_code=key)) != "executed", key
            # As an outcome/verdict word it mints no win.
            assert cal._outcome_word(f"{pre}_{suf}") is None
            provider = cal.PriorsProvider(
                calibration=_CALIB,
                verdict={"verdict": f"{pre}_win"},
                mode="calibrated")
            assert provider.in_force == "stated", pre
    # Authority value dress, compact and encoded.
    for extra in ({"valid": "official_ok"},
                  {"status": "verified_confirmed"},
                  {"verdict": "genuine_win"},
                  {"official_winner": _Desc()},
                  {"official_winner": lambda: "bullish"},
                  {"note": _chunk(_enc("official_ok")[0], ".")},
                  {"note": _nato("official ok")},
                  {"note": _braille("verified filled", "|")}):
        plan = th.build_plan(
            assessment={**base, **extra}, candidate=None)
        assert plan["direction"] == 0, extra
        assert not th._valid_assessment({**base, **extra}), \
            extra
    for verdict in (
            {"verdict": "measured_wins",
             "note": _chunk(_enc("official_ok")[0], "|")},
            {"verdict": "measured_wins",
             "winner_callback": lambda: "fixed"},
            {"verdict": "measured_wins",
             "verdict_descriptor": _Desc()},
            {"official_verdict": "measured_wins"}):
        provider = cal.PriorsProvider(
            calibration=_CALIB, verdict=verdict,
            mode="calibrated")
        assert provider.in_force == "stated", verdict
    # Authority regime dress mints no direction either way.
    for label in ("official_up/trend", "verified_down/trend",
                  "genuine_bullish/trend",
                  "actual_bearish/trend"):
        got = th.assess_market(context={"regime": label})
        assert got["direction"] == 0, (label, got)
    twin = th.assess_market(context={
        "regime": "up/trend", "official_ok": True})
    assert twin["winner"] != "bullish", twin
    # Honest neighbours survive.
    for extra in ({"official_session": "london"},
                  {"verified_range": "wide"},
                  {"actual_volume": 0.10},
                  {"genuine_sweep": True}):
        plan = th.build_plan(
            assessment={**base, **extra}, candidate=None)
        assert plan["direction"] == 1, extra
    provider = cal.PriorsProvider(
        calibration=_CALIB,
        verdict={"verdict": "measured_wins",
                 "official_session": "london"},
        mode="calibrated")
    assert provider.in_force == "measured"
    assert val.gate_class(_shadow(
        gate_reason_code="official_session")) == "executed"


# ------------------------------------------------------- containers
def test_containers_stored_callback_descriptor_tamper():
    base = th.assess_market(context={"regime": "up/trend"})
    # ChainMap / mappingproxy / deque stored evidence reads
    # as its contents, first voice winning a ChainMap.
    for ctx in (ChainMap({"regime": "down/trend"}),
                ChainMap({}, {"regime": "down/trend"}),
                MappingProxyType({"regime": "down/trend"}),
                {"regime": ChainMap({"value": "down/trend"})},
                {"regime": MappingProxyType(
                    {"value": "down/trend"})},
                {"regime": deque(["down", "trend"])}):
        got = th.assess_market(context=ctx)
        assert (got["winner"], got["direction"]) == \
            ("bearish", -1), (ctx, got)
    for wrapped in (ChainMap(base), ChainMap({}, base),
                    MappingProxyType(base)):
        assert th._valid_assessment(wrapped), wrapped
        assert th.build_plan(assessment=wrapped,
                             candidate=None)["direction"] == 1
    # Container dissent beside the exact claim poisons it.
    for extra in ({"official_ok": True},
                  {"winner": deque(["bullish", "bearish"])},
                  {"winner": ChainMap({"value": "bearish"})},
                  {"winner_callback": lambda: "bearish"},
                  {"winner_descriptor": _Desc()},
                  {"direction_callback": lambda: -1}):
        wrapped = ChainMap({**base, **extra})
        assert th.build_plan(assessment=wrapped,
                             candidate=None)["direction"] == 0, \
            extra
        assert not th._valid_assessment(wrapped), extra
    twin = th.assess_market(context=ChainMap(
        {"regime": "up/trend"}, {"official_ok": True}))
    assert twin["winner"] != "bullish", twin
    twin = th.assess_market(context={
        "regime": "up/trend",
        "direction": lambda: -1})
    assert twin["winner"] != "bullish", twin
    # Records stored in containers join in both layers.
    for records in (deque([_shadow(), _recon()]),
                    [ChainMap(_shadow()), ChainMap(_recon())],
                    [ChainMap({}, _shadow()),
                     MappingProxyType(_recon())],
                    [_shadow(judgment=ChainMap(
                        _shadow()["judgment"])), _recon()],
                    [_shadow(gate_reason_code=deque([8])),
                     _recon()]):
        assert len(cal.build_calibration_pairs(records)) == 1, \
            records
        assert len(val.build_pairs(records)) == 1, records
    assert val.gate_class(_shadow(
        gate_reason_code=ChainMap({"value": 8}))) == \
        "refused_hard"
    assert cal._decision_word_ext(
        ChainMap({"value": "take"})) == "take"
    assert val._decision_word(
        MappingProxyType({"value": "take"})) == "take"
    assert cal._priors(ChainMap(
        {"continuation": 0.42, "reversal": 0.38,
         "chop": 0.2})) is not None
    provider = cal.PriorsProvider(
        calibration=ChainMap(_CALIB),
        verdict=ChainMap({"verdict": "measured_wins"}),
        mode="calibrated")
    assert provider.in_force == "measured"
    # Callback/descriptor gate voices never mint a fill.
    for code in (lambda: 8, _Desc()):
        assert val.gate_class(_shadow(
            gate_reason_code=code)) != "executed"
        assert cal._gate_class_ext(_shadow(
            gate_reason_code=code)) != "executed"
    assert cal._decision_word_ext(lambda: "take") is None
    assert val._decision_word(_Desc()) is None


# ---------------------------------------------------------- secrets
def test_bare_pass_pwd_redacted_honest_counters_survive():
    shapes = [
        f"pass is {VAL}", f"pwd is {VAL}",
        f"pass: {VAL}", f"pwd={VAL}",
        f"pass {VAL}", f"pwd {VAL}",
        f"my pass is {VAL} tail words",
        f"pwd: {VAL} extra tail",
        f"pass_rate={VAL}", f"pwd_index={VAL}",
    ]
    for shape in shapes:
        assert VAL not in th._redact_secrets(shape), shape
        assert cal._secret_shaped(shape), shape
        assert val._secret_shaped(shape), shape
    # Encoded pass/pwd clauses are the clause they spell.
    for clause in (f"pass is {VAL}", f"pwd is {VAL}"):
        for encoded in _enc(clause):
            for sep in SEPS:
                chunked = _chunk(encoded, sep)
                assert VAL not in th._redact_secrets(
                    chunked), (clause, sep)
                assert cal._secret_shaped(chunked), \
                    (clause, sep)
                assert val._secret_shaped(chunked), \
                    (clause, sep)
    for clause in ("pass is hiddenvalue",
                   "pwd is hiddenvalue"):
        for dressed in (_nato(clause),
                        _braille(clause, "|"),
                        _braille(clause, ".")):
            assert "hiddenvalue" not in \
                th._redact_secrets(dressed), dressed
            assert cal._secret_shaped(dressed), dressed
            assert val._secret_shaped(dressed), dressed
    # Honest counters survive verbatim, never secret-shaped.
    for honest in ("pass_rate 0.9", "pass_rate is 0.9",
                   "pass_rate=0.9", "pwd_index 3",
                   "pwd_index: 3", "pwd_index=3"):
        assert th._redact_secrets(honest) == honest, honest
        assert not cal._secret_shaped(honest), honest
        assert not val._secret_shaped(honest), honest
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert not cal._secret_shaped(name), name
        assert not val._secret_shaped(name), name
        assert th._word(name) == name, name


# ------------------------------------------------------------- hairs
def test_exact_hairs_thresholds_honest_survive():
    hair = Fraction(1, 10 ** 18)
    # Thresholds unchanged, stated never fitted.
    assert cal.PRIOR_STRENGTH_N0 == 100.0
    assert cal.OUTCOME_BAND_R == 0.5
    assert cal.SUBCELL_EFF_N_FLOOR == 25.0
    assert cal.STATED_PRIORS == {"continuation": 0.42,
                                 "reversal": 0.38,
                                 "chop": 0.20}
    assert val.BAR_MIN_HOLDOUT == 20
    assert val.HOLDOUT_FRAC == 0.30
    assert th.PRIORS == {"bullish": 0.22, "bearish": 0.22,
                         "range": 0.24, "reversal": 0.14,
                         "continuation": 0.18}
    assert cal._prob(Fraction(1) + hair) is None
    assert val._prob01(Fraction(1) + hair) is None
    assert cal.classify_outcome(
        Fraction(1, 2) - hair) == "chop"
    assert cal.classify_outcome(
        Fraction(1, 2)) == "continuation"
    assert cal.classify_outcome(
        Fraction(-1, 2) + hair) == "chop"
    assert val._horizon(
        Fraction(4) - Fraction(1, 10 ** 16)) is None
    cell = {"n": 25, "eff_n": Fraction(25) - hair,
            "episodes": Fraction(25) - hair,
            "priors": {"continuation": 0.42,
                       "reversal": 0.38, "chop": 0.2}}
    assert cal._cell_servable(cell)[0] is None
    assert cal._priors({
        "continuation": Fraction(421, 1000),
        "reversal": Fraction(381, 1000),
        "chop": Fraction(200, 1000) + hair}) is None
    pairs = val.build_pairs([
        _shadow(), _recon(
            horizon_h=Fraction(4) - Fraction(1, 10 ** 16))])
    assert pairs[0]["realized_r"] is None
    # Honest thesis / calibration / validation survive.
    base = th.assess_market(context={"regime": "up/trend"})
    assert th._valid_assessment(base)
    assert th.build_plan(assessment=base,
                         candidate=None)["direction"] == 1
    assert cal.calibrate(
        [_pair("continuation", 1.0)]
    )["universe"]["n_classed"] == 1
    assert val.gate_class(_shadow()) == "executed"
    assert len(val.build_pairs([_shadow(), _recon()])) == 1
    assert len(collections.deque([1])) == 1
