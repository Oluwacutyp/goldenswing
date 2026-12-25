"""Judgment14 slice C: thesis revision / calibration
outcome / validation degenerate audit.  Fresh encoded and
confusable dissent+identity twins (Morse, uu, ROT47,
Caesar, NATO, Braille, Bacon, base58, binary, octal,
leet, atbash, reverse, punycode, UTF-7), synonym
win/loss/valid/invalid twins, container/generator/
descriptor TOCTOU, Fraction hairs at thresholds, dressed
losses as wins both ways, fresh secret shapes.  Secret
fixtures are runtime-assembled; destructive probes are
scratch-only (none here)."""
from __future__ import annotations

import base64
import collections
from fractions import Fraction
from types import MappingProxyType

from goldenswing.execution import judgment_calibration as cal
from goldenswing.execution import judgment_thesis as th
from goldenswing.execution import judgment_validation as val
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

VAL = "".join(["abc123", "XYZvalue99"])  # noqa: FLY002


def _morse(s):
    m = {"a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
         "e": ".", "f": "..-.", "g": "--.", "h": "....",
         "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
         "m": "--", "n": "-.", "o": "---", "p": ".--.",
         "q": "--.-", "r": ".-.", "s": "...", "t": "-",
         "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
         "y": "-.--", "z": "--..", "/": "-..-.",
         "_": "..--.-", ".": ".-.-.-", " ": "/"}
    return " ".join(m[c] for c in s)


def _caesar(s, n):
    return "".join(
        chr((ord(c) - 97 + n) % 26 + 97) if c.islower() else c
        for c in s)


def _atbash(s):
    return "".join(
        chr(219 - ord(c)) if c.islower() else c for c in s)


def _rot47(s):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in s)


def _nato(s):
    n = {"a": "alfa", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "x-ray",
         "y": "yankee", "z": "zulu", "/": "slash",
         "_": "underscore", ".": "period", " ": "space"}
    return " ".join(n[c] for c in s)


def _braille(s):
    b = {"a": "⠁", "b": "⠃", "c": "⠉", "d": "⠙", "e": "⠑",
         "f": "⠋", "g": "⠛", "h": "⠓", "i": "⠊", "j": "⠚",
         "k": "⠅", "l": "⠇", "m": "⠍", "n": "⠝", "o": "⠕",
         "p": "⠏", "q": "⠟", "r": "⠗", "s": "⠎", "t": "⠞",
         "u": "⠥", "v": "⠧", "w": "⠺", "x": "⠭", "y": "⠽",
         "z": "⠵", "/": "⠌", "_": "⠸", ".": "⠨", " ": " "}
    return "".join(b[c] for c in s)


def _bacon(s):
    return " ".join(
        "".join("B" if (ord(c) - 97) >> i & 1 else "A"
                for i in (4, 3, 2, 1, 0))
        if c.islower() else c for c in s)


def _b58(s):
    alpha = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz")
    num = int.from_bytes(s.encode(), "big")
    out = ""
    while num:
        num, rem = divmod(num, 58)
        out = alpha[rem] + out
    return out


def _uu(s):
    data = s.encode()
    lines = []
    for i in range(0, len(data), 45):
        chunk = data[i:i + 45]
        line = chr(len(chunk) + 32)
        for j in range(0, len(chunk), 3):
            grp = chunk[j:j + 3].ljust(3, b"\0")
            vals = [grp[0] >> 2,
                    ((grp[0] & 3) << 4) | (grp[1] >> 4),
                    ((grp[1] & 15) << 2) | (grp[2] >> 6),
                    grp[2] & 63]
            line += "".join(
                chr(v + 32) if v else "`" for v in vals)
        lines.append(line)
    return "\n".join(lines)


def _utf7(s):
    return "+" + base64.b64encode(
        s.encode("utf-16-be")).decode().rstrip("=") + "-"


def _puny(s):
    return "xn--" + s.replace("/", "-").encode(
        "punycode").decode()


_ENC = {
    "morse": _morse, "uu": _uu, "rot47": _rot47,
    "caesar3": lambda s: _caesar(s, 3),
    "caesar25": lambda s: _caesar(s, 25),
    "nato": _nato, "braille": _braille, "bacon": _bacon,
    "base58": _b58,
    "binary": lambda s: " ".join(
        format(ord(c), "08b") for c in s),
    "octal": lambda s: " ".join(
        format(ord(c), "03o") for c in s),
    "leet": lambda s: (s.replace("o", "0").replace("e", "3")
                       .replace("a", "@").replace("s", "$")
                       .replace("t", "+")),
    "atbash": _atbash, "reverse": lambda s: s[::-1],
    "punycode": _puny, "utf7": _utf7,
}


class _Flip:
    """Iterable whose every read flips its voice."""

    def __init__(self, rows):
        self.rows = rows
        self.n = 0

    def __iter__(self):
        row = self.rows[min(self.n, len(self.rows) - 1)]
        self.n += 1
        return iter(row)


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


# ---------------------------------------------------------- thesis
def test_thesis_fresh_encoded_regime_posture_smt():
    for name, fn in _ENC.items():
        got = th.assess_market(
            context={"regime": fn("down/trend")})
        assert (got["winner"], got["direction"]) == \
            ("bearish", -1), (name, got)
        # Encoded dissent beside an exact claim poisons it.
        twin = th.assess_market(context={
            "regime": "up/trend",
            "regime_getter": fn("down/trend")})
        assert twin["winner"] != "bullish", (name, twin)
        # Encoded direction field dissenting likewise.
        stated = th.assess_market(context={
            "regime": "up/trend",
            "direction": fn("down")})
        assert stated["winner"] != "bullish", (name, stated)
    for name, fn in _ENC.items():
        got = th.assess_market(context={
            "posture": fn("defensive"),
            "smt": fn("divergence")})
        assert got["inputs"]["posture"] == "defensive", \
            (name, got["inputs"])
        assert got["inputs"]["smt"] == "divergence", \
            (name, got["inputs"])
    # Confusable twins are the word they render as.
    for label in ("dօwn/trend", "ԁown/trend", "dowո/trend",
                  "dοwn/trend", "down/τrend"):
        got = th.assess_market(context={"regime": label})
        assert got["direction"] == -1, label
    # Direction synonyms, both ways.
    for word in ("plummeting", "nosediving", "freefalling",
                 "collapsing", "cratering"):
        assert th._direction(word) == -1, word
    for word in ("soaring", "skyrocketing", "mooning",
                 "lifting", "ascending"):
        assert th._direction(word) == 1, word


def test_thesis_synonym_valid_invalid_and_containers():
    base = th.assess_market(context={"regime": "up/trend"})
    assert base["winner"] == "bullish"
    for extra in ({"winner_getter": "bearish"},
                  {"winner_accessor": _Desc()},
                  {"champion": "bearish"},
                  {"victor": "bearish"},
                  {"prevailing_scenario": "bearish"},
                  {"losing_scenario": "bullish"},
                  {"valid": False},
                  {"is_valid": "invalid"},
                  {"validity": "void"},
                  {"status": "annulled"},
                  {"decision": "stand_down"},
                  {"verdict": "defeated"}):
        plan = th.build_plan(
            assessment={**base, **extra}, candidate=None)
        assert plan["direction"] == 0, extra
        assert not th._valid_assessment({**base, **extra}), \
            extra
    # Honest twins do not poison.
    plan = th.build_plan(assessment={
        **base, "winner_getter": "bullish",
        "champion": "bullish", "valid": True,
        "losing_scenario": "bearish"}, candidate=None)
    assert plan["direction"] == 1
    # Honest containers are their contents, read once.
    for regime in (collections.deque(["down", "trend"]),
                   (x for x in ["down", "trend"]),
                   _Flip([["down", "trend"],
                          ["up", "trend"]])):
        got = th.assess_market(context={"regime": regime})
        assert (got["winner"], got["direction"]) == \
            ("bearish", -1), got
    got = th.assess_market(context=MappingProxyType(
        {"regime": "down/trend"}))
    assert got["direction"] == -1
    # A flipping winner container is snapshotted once:
    # dissent scan and plan read the same voice.
    plan = th.build_plan(assessment={
        **base, "winner": _Flip([["bullish"], ["bearish"]])},
        candidate=None)
    assert plan["direction"] in (0, 1)
    assert plan["direction"] == 1  # first snapshot voice


def test_thesis_fresh_secrets_and_honest_names():
    shapes = [
        f"postgres://user:{VAL}@host/db",
        f"https://user:{VAL}@host/",
        f"123456789:AA{VAL}AA{VAL}",
        f"SG.{VAL}.{VAL}",
        f"https://hooks.slack.com/services/T0/B0/{VAL}",
        f"npm_{VAL}{VAL}", f"hf_{VAL}{VAL}",
        f"glpat-{VAL}{VAL}", f"shpat_{VAL}{VAL}",
        f"signing key is {VAL}", f"master key is {VAL}",
        f"encryption key is {VAL}",
        f"backup codes are {VAL}",
        f"connection string is {VAL}",
        f"recovery codes are {VAL}",
        "4111 1111 1111 1111", "078-05-1120",
    ]
    for shape in shapes:
        assert VAL not in th._redact_secrets(shape), shape
        assert "4111" not in th._redact_secrets(shape)
        assert cal._secret_shaped(shape), shape
        assert val._secret_shaped(shape), shape
    for name, fn in _ENC.items():
        clause = fn("seed phrase is hiddenvalue")
        assert "hiddenvalue" not in th._redact_secrets(clause), name
        assert cal._secret_shaped(clause), name
        assert val._secret_shaped(clause), name
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert not cal._secret_shaped(name), name
        assert not val._secret_shaped(name), name
        assert th._word(name) == name, name


# ----------------------------------------------------- calibration
def test_calibration_fresh_encoded_identity_outcome():
    for name, fn in _ENC.items():
        assert cal._outcome_word(fn("continuation")) == \
            "continuation", name
        assert cal._outcome_word(fn("reversal")) == \
            "reversal", name
        assert cal.cell_key(fn("trend"), fn("with_bias")) \
            == "trend|with_bias", name
        assert cal.rel_direction(fn("down"), 1) == \
            "against_bias", name
        assert cal._decision_word_ext(fn("take")) == \
            "take", name
        assert cal._decision_word_ext(fn("abstain")) == \
            "abstain", name
    for word in ("տake", "τake", "tαke", "tɐke"):
        assert cal._decision_word_ext(word) == "take", word
    # Win/loss/flat synonyms class by the R they ride:
    # a dressed loss is never a win, either way.
    for outcome, r, classed in (
            ("winning", 1.0, 1), ("winner", -1.0, 0),
            ("profitable", 1.0, 1), ("gain", -1.0, 0),
            ("losing", -1.0, 1), ("loss", 1.0, 0),
            ("defeat", -1.0, 1), ("victorious", -1.0, 0),
            ("flat", 0.1, 1), ("breakeven", 1.0, 0),
            ("continuation", -1.0, 0),
            ("reversal", 1.0, 0)):
        body = cal.calibrate([_pair(outcome, r)])
        assert body["universe"]["n_classed"] == classed, \
            (outcome, r, body["universe"])
    for word in ("engage", "participate", "enter_trade"):
        assert cal._decision_word_ext(word) == "take", word
    for word in ("fold", "bail", "stand_pat", "sit_tight",
                 "watch", "observe"):
        assert cal._decision_word_ext(word) == \
            "abstain", word


def test_calibration_verdict_twins_and_containers():
    calib = {"cells": {"trend|with_bias": {
        "n": 100, "eff_n": 100, "episodes": 100,
        "measured": {"continuation": 0.6,
                     "reversal": 0.2, "chop": 0.2},
        "priors": {"continuation": 0.51,
                   "reversal": 0.29, "chop": 0.2}}}}
    for verdict in ({"verdict": "measured_wins"},
                    {"verdict": "measured_prevails"},
                    {"verdict": "fixed_loses"},
                    {"verdict": _morse("measured_wins")}):
        provider = cal.PriorsProvider(
            calibration=calib, verdict=verdict,
            mode="calibrated")
        assert provider.in_force == "measured", verdict
    for verdict in (
            {"verdict": "measured_wins",
             "verdict2": "fixed_holds"},
            {"verdict": "measured_wins",
             "verdict_getter": "measured_loses"},
            {"verdict": "measured_wins",
             "outcome": "defeated"},
            {"verdict": "measured_wins", "valid": False},
            {"verdict": "measured_wins",
             "is_valid": "invalid"},
            {"verdict": "measured_loses"}):
        provider = cal.PriorsProvider(
            calibration=calib, verdict=verdict,
            mode="calibrated")
        assert provider.in_force == "stated", verdict
    # Honest containers: deque records, mappingproxy
    # priors/scenarios, flipping gate code read once.
    assert len(cal.build_calibration_pairs(
        collections.deque([_shadow(), _recon()]))) == 1
    assert cal._priors(MappingProxyType(
        {"continuation": 0.42, "reversal": 0.38,
         "chop": 0.2})) is not None
    shadow = _shadow(
        gate_reason_code=_Flip([[8], [5], [5]]))
    pairs = cal.build_calibration_pairs([shadow, _recon()])
    assert pairs[0]["gate"] == "refused_hard", pairs
    shadow = _shadow(
        gate_reason_code=collections.deque([8]))
    pairs = cal.build_calibration_pairs([shadow, _recon()])
    assert pairs[0]["gate"] == "refused_hard", pairs


# ------------------------------------------------------ validation
def test_validation_fresh_encoded_gate_decision_type():
    for name, fn in _ENC.items():
        assert val._decision_word(fn("take")) == "take", name
        assert val._decision_word(fn("abstain")) == \
            "abstain", name
        assert val._type_word(fn("judgment")) == \
            "judgment", name
        assert val._category_of(
            {"gate_reason_code": fn("gate.friction")}) == 8, \
            name
        shadow = _shadow(
            gate_reason_code=fn("gate.friction"))
        assert val.gate_class(shadow) == \
            "refused_hard", name
    for word in ("malformed_geometry", "degenerate_geometry",
                 "bad_geometry", "geometry_void"):
        assert val.gate_class(_shadow(
            gate_reason_code=word)) == "not_a_decision", word
    for word in ("unevaluated", "unscored", "not_assessed"):
        assert val.gate_class(_shadow(
            gate_reason_code=word)) == "not_a_decision", word
    for word in ("margin_call", "liquidation_risk",
                 "exposure_breach", "drawdown_breach"):
        assert val.gate_class(_shadow(
            gate_reason_code=word)) == "refused_hard", word
    # Containers: deque/custom/mappingproxy/flipping.
    assert val.gate_class(_shadow(
        gate_reason_code=collections.deque([8]))) == \
        "refused_hard"
    assert val.gate_class(MappingProxyType(
        {"gate_result": "executed",
         "gate_reason_code": 8})) == "refused_hard"
    assert len(val.build_pairs(collections.deque(
        [_shadow(), _recon()]))) == 1
    shadow = _shadow(
        gate_reason_code=_Flip([[8], [5], [5]]))
    pairs = val.build_pairs([shadow, _recon()])
    assert pairs[0]["gate"] == "refused_hard", pairs
    assert val._decision_word(
        collections.deque(["take"])) == "take"


def test_fraction_hairs_at_thresholds():
    hair = Fraction(1, 10 ** 18)
    assert cal._prob(Fraction(1) + hair) is None
    assert val._prob01(Fraction(1) + hair) is None
    assert cal._fin(Fraction(25) - Fraction(1, 10 ** 15)) \
        < 25
    assert val._horizon(
        Fraction(4) - Fraction(1, 10 ** 16)) is None
    assert cal.classify_outcome(
        Fraction(1, 2) - hair) == "chop"
    assert cal.classify_outcome(
        Fraction(-1, 2) + hair) == "chop"
    # A sub-cell a hair under the eff-n floor never serves.
    cell = {"n": 25, "eff_n": Fraction(25) - hair,
            "episodes": Fraction(25) - hair,
            "priors": {"continuation": 0.42,
                       "reversal": 0.38, "chop": 0.2}}
    assert cal._cell_servable(cell)[0] is None
    # Priors a hair past the sum tolerance are forged.
    assert cal._priors({
        "continuation": Fraction(421, 1000),
        "reversal": Fraction(381, 1000),
        "chop": Fraction(200, 1000) + hair}) is None
    # Horizon a hair off joins nothing.
    pairs = val.build_pairs([
        _shadow(), _recon(
            horizon_h=Fraction(4) - Fraction(1, 10 ** 16))])
    assert pairs[0]["realized_r"] is None
    # Exact tiny means: a win dressed as a 4dp tie is a
    # win; a loss dressed as a tie is a loss.
    rows = []
    for i in range(10):
        rows.append({
            "ts": f"2026-01-01T{i:02d}:00:00Z",
            "playbook": f"t{i}",
            "judgment_decision": "take", "gate": "executed",
            "realized_r": Fraction(1, 100000),
            "expected_r": 0, "confidence": 0.5})
        rows.append({
            "ts": f"2026-01-02T{i:02d}:00:00Z",
            "playbook": f"a{i}",
            "judgment_decision": "abstain",
            "gate": "executed",
            "realized_r": Fraction(-1, 100000),
            "expected_r": 0, "confidence": 0.5})
    stats = val._segment_stats(rows)
    assert stats["judgment"]["take_mean_r_exact"] > \
        stats["judgment"]["abstain_mean_r_exact"]
    assert stats["judgment"]["take_mean_r_exact"] > 0
