"""Judgment16 slice C: thesis / validation / audit / go.

Births past judgment15c: uu/morse/punycode/reversed/
atbash/caesar/base85/ascii85/rot13 dress of direction/
regime/posture/decision/type/gate/slot/band/identity/
secret words; authority synonyms (approved/validated/
attested/endorsed/sanctioned/legitimate/legit/officially/
authorised/authorized) and transformed/encoded/NATO/
morse authority beside a stem (and a dressed stem beside
plain authority) never minting valid/fill/hit/verdict;
callback/container mutation pin/restore, checksummed
caches, minted verdicts consumed current+later, lying
numpy types.  Honest approved_volume/official_session/
pass_rate/xn--mnchen-3ya stand; registry 139, priors/
bands/thresholds exact.  Secrets runtime-assembled."""
from __future__ import annotations

import base64
import binascii
import codecs

import numpy as np
import pytest

from goldenswing.execution import judgment_audit as aud
from goldenswing.execution import judgment_go as go
from goldenswing.execution import judgment_thesis as th
from goldenswing.execution import judgment_validation as val
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

VAL = "".join(["hunter", "2-", "x9", "value"])  # noqa: FLY002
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
    "u": "uniform", "v": "victor", "w": "whisky", "x": "xray",
    "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_AUTH16 = (
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized")


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _nato(word):
    return " ".join(_NATO[c] for c in word if c.isalpha())


def _dress(word):
    raw = word.encode()
    b85 = base64.b85encode(raw).decode()
    a85 = base64.a85encode(raw).decode()
    forms = [
        b85, a85, "<~" + a85 + "~>", "<~" + b85 + "~>",
        b85[:4] + " " + b85[4:], a85[:4] + " " + a85[4:],
        binascii.b2a_uu(raw).decode().strip(),
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH)]
    if word.isalpha():
        forms += [_morse(word), _morse(word, "/"),
                  _morse(word, "|"),
                  _morse(word).replace("-", "—")
                  .replace(".", "·"),
                  _morse(word, " / ")]
        forms += [f"xn--{word}-",
                  (word + "ü").encode("idna").decode()]
    if len(word) >= 5:
        forms += [_caesar(word, 3), _caesar(word, 7)]
    return forms


def _marker(word):
    """Unambiguous encodings only (identity dress)."""
    return _dress(word)[:7] + (
        [_morse(word), _morse(word, "|"),
         f"xn--{word}-",
         (word + "ü").encode("idna").decode()]
        if word.isalpha() else [])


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


_SLOT = {"n": 10, "hits": 5, "expected_n": 10,
         "sum_expected_r": 5.0, "sum_realized_r": 2.0}


def _verdict(**kw):
    v = {"mode": "live", "rung": "code",
         "decision": "abstain", "direction": 0,
         "expected_r": None, "confidence": 0.0,
         "confidence_basis": "reads split",
         "expected_r_basis": "no payoff",
         "market_state": {}, "structure": {"reads": []},
         "reason": "no edge", "reason_category": 3}
    v.update(kw)
    return v


# ---------------------------------------------------------- births
def test_thesis_births_direction_regime_posture():
    for form in _dress("down"):
        assert th._direction(form) == -1, form
        twin = th.assess_market(context={
            "regime": "up/trend", "direction": form})
        assert twin["winner"] != "bullish", (form, twin)
    for form in _dress("down/trend"):
        got = th.assess_market(context={"regime": form})
        assert (got["winner"], got["direction"]) == \
            ("bearish", -1), (form, got)
    for form in _dress("defensive"):
        got = th.assess_market(context={"posture": form})
        assert got["inputs"]["posture"] == \
            "defensive", (form, got["inputs"])
    for form in _marker("pb_one"):
        assert th._child_identity(form) == \
            th._child_identity("pb_one"), form
        assert val._canon_label(form) == "pb_one", form


def test_validation_births_decision_type_gate_pairs():
    for form in _dress("take"):
        assert val._decision_word(form) == "take", form
    for form in _dress("abstain"):
        assert val._decision_word(form) == "abstain", form
    for form in _dress("judgmentshadow"):
        assert val._type_word(form) == "judgment", form
    for form in _dress("gatefriction"):
        assert val._category_of(
            {"gate_reason_code": form}) == 8, form
        assert val.gate_class(_shadow(
            gate_reason_code=form)) == \
            "refused_hard", form
    for form in (_dress("judgmentshadow")[0],
                 _dress("judgmentshadow")[6],
                 _morse("judgmentshadow", "|"),
                 ("judgmentshadow" + "ü")
                 .encode("idna").decode()):
        assert len(val.build_pairs(
            [_shadow(type=form), _recon()])) == 1, form
    for form in (_dress("take")[0], _dress("take")[6],
                 _morse("take", "|")):
        shadow = _shadow()
        shadow["judgment"] = dict(
            shadow["judgment"], decision=form)
        pairs = val.build_pairs([shadow, _recon()])
        assert pairs[0]["judgment_decision"] == \
            "take", form


def test_audit_births_slot_band_identity():
    for form in _dress("hits"):
        assert aud._canon_key(form) == "hits", form
        slot = dict(_SLOT)
        slot[form] = 0
        assert aud.calibration_view(
            {"0.75-1.01": slot}) == {}, form
    for form in _dress("expectedn"):
        assert aud._canon_key(form) == "expectedn", form
    for form in _marker("0.75-1.01"):
        view = aud.calibration_view({form: dict(_SLOT)})
        assert view["0.75-1.01"]["hit_rate"] == 0.5, form
        twin = aud.calibration_view({
            "0.75-1.01": dict(_SLOT),
            form: dict(_SLOT, hits=0,
                       sum_realized_r=-1.0)})
        assert twin == {}, form
        buckets = {form: dict(_SLOT)}
        aud.calibration_add(
            buckets, confidence=0.8, expected_r=0.5,
            realized_r=1.0)
        assert list(buckets) == [form], form
        assert buckets[form]["n"] == 10, form


def test_go_births_key_twin_and_secret():
    for form in _dress("direction"):
        assert go._jsonable(
            {"direction": 1, form: -1}) == \
            {"direction": 1}, form
        # Dressed alone is absent in both rungs: kept
        # as itself, never renamed into a voice.
        assert go._jsonable({form: -1}) == {form: -1}, form
    go._validate_go_verdict(_verdict())
    for form in _dress("password"):
        for text in (f"{form} {VAL}", f"{form}={VAL}",
                     f"{form} is {VAL}"):
            with pytest.raises(go.JudgmentGoError):
                go._validate_go_verdict(
                    _verdict(reason=text))
    for clause in (f"password is {VAL}",
                   f"password={VAL}"):
        for form in _dress(clause):
            with pytest.raises(go.JudgmentGoError):
                go._validate_go_verdict(
                    _verdict(reason=form))


def test_secret_births_thesis_validation():
    for form in _dress("password"):
        for text in (f"{form} {VAL}", f"{form}={VAL}",
                     f"{form} is {VAL}"):
            assert VAL not in th._redact_secrets(text), text
            assert val._secret_shaped(text), text
    for clause in (f"password is {VAL}",
                   f"password={VAL}",
                   f"password {VAL}"):
        for form in _dress(clause):
            assert VAL not in th._redact_secrets(form), form
            assert val._secret_shaped(form), form


# ------------------------------------------------------- authority
def test_authority_synonyms_never_mint():
    base = th.assess_market(context={"regime": "up/trend"})
    assert base["winner"] == "bullish"
    assert th._valid_assessment(base)
    for auth in _AUTH16:
        for suf in ("ok", "filled", "win", "valid",
                    "connected", "healthy", "confirmed",
                    "demo", "winner", "verdict"):
            key = f"{auth}_{suf}"
            assert not th._valid_assessment(
                {**base, key: True}), key
            assert th.build_plan(
                assessment={**base, key: True},
                candidate=None)["direction"] == 0, key
            assert val.gate_class(_shadow(
                gate_reason_code=key)) != "executed", key
        slot = dict(_SLOT)
        slot[f"{auth}_hits"] = 0
        assert aud.calibration_view(
            {"0.75-1.01": slot}) == {}, auth
        with pytest.raises(go.JudgmentGoError):
            go._validate_go_verdict(_verdict(
                reason=f"{auth} filled"))
    # Honest neighbours stand.
    for extra in ({"approved_volume": 12.0},
                  {"validated_range": "wide"},
                  {"attested_session": "london"},
                  {"endorsed_sweep": True},
                  {"official_volume": 12.0},
                  {"real_volume": 3.0},
                  {"true_range": 1.2},
                  {"note": "official "
                           + _dress("volume")[0]},
                  {"note": "xn--mnchen-3ya"}):
        assert th.build_plan(
            assessment={**base, **extra},
            candidate=None)["direction"] == 1, extra
    assert val.gate_class(_shadow(
        gate_reason_code="approved_session")) == "executed"
    go._validate_go_verdict(_verdict(
        reason="approved session range wide"))


def test_transformed_authority_never_mints():
    base = th.assess_market(context={"regime": "up/trend"})
    keys = []
    for form in _dress("official"):
        keys.append(form + "_ok")
    for form in _dress("filled"):
        keys.append("official_" + form)
        keys.append("approved_" + form)
    for form in _dress("approved"):
        keys.append(form + "_filled")
    keys += [_nato("officialok"), _morse("officialok"),
             _nato("official") + "_ok",
             _morse("official") + "_ok",
             _nato("approved") + " " + _nato("filled"),
             _morse("approvedfilled"),
             _nato("approvedfilled")]
    keys += _dress("officialok")
    keys += _dress("approvedfilled")
    for key in keys:
        assert not th._valid_assessment(
            {**base, key: True}), key
        assert th.build_plan(
            assessment={**base, key: True},
            candidate=None)["direction"] == 0, key
        assert val.gate_class(_shadow(
            gate_reason_code=key)) != "executed", key
    # Dressed authority beside a slot field voids it.
    for form in _dress("approved"):
        slot = dict(_SLOT)
        slot[form + "_hits"] = 0
        assert aud.calibration_view(
            {"0.75-1.01": slot}) == {}, form


# ------------------------------------------- callback / container
def test_thesis_callback_rebinding_cache_restored():
    base = th.assess_market(context={"regime": "up/trend"})
    names = ("_AUTH_PRE", "_authority_word",
             "_fresh_candidates_uncached", "PRIORS",
             "_DRESSED_KNOWN")
    saved = {n: getattr(th, n) for n in names}
    priors = dict(th.PRIORS)
    known = set(th._DRESSED_KNOWN)

    def evil():
        th._AUTH_PRE = ()
        th._authority_word = lambda t: False
        th._fresh_candidates_uncached = lambda t: ["down"]
        th._fresh_candidates("zzzqqq16")
        th.PRIORS.clear()
        th.PRIORS.update({"bullish": 0.99, "bearish": 0.0,
                          "range": 0.0, "reversal": 0.0,
                          "continuation": 0.01})
        th._DRESSED_KNOWN.clear()
        yield "up"

    try:
        got = th.assess_market(context={
            "regime": "up/trend", "direction": evil(),
            "approved_ok": True})
        assert got["winner"] != "bullish", got
        # Minted assessment consumed under the callback.
        plan = th.build_plan(
            assessment={**base, "voice": evil(),
                        "approved_ok": True},
            candidate=None)
        assert plan["direction"] == 0, plan
        for name, value in saved.items():
            assert getattr(th, name) is value, name
        assert th.PRIORS == priors
        assert th._DRESSED_KNOWN == known
        # Cache poison planted mid-scan never decides
        # the next judge, current or later.
        assert th._fresh_candidates("zzzqqq16") != ["down"]
        later = th.assess_market(
            context={"regime": "zzzqqq16"})
        assert later["winner"] != "bearish", later
        assert th.assess_market(context={
            "regime": "up/trend"})["winner"] == "bullish"
        assert th.build_plan(
            assessment=base, candidate=None)["direction"] == 1
    finally:
        for name, value in saved.items():
            setattr(th, name, value)
        th.PRIORS.clear()
        th.PRIORS.update(priors)
        th._DRESSED_KNOWN.clear()
        th._DRESSED_KNOWN.update(known)
        cache = getattr(th, "_fresh_candidates_cached", None)
        if cache is not None and hasattr(cache, "cache_clear"):
            cache.cache_clear()


def test_thesis_container_mutation_refused():
    base = th.assess_market(context={"regime": "up/trend"})

    def mutating():
        lst = ["ok"]

        def evil():
            lst.append({"approved_filled": False})
            yield "ok"

        return lst, evil()

    lst, gen = mutating()
    got = th.assess_market(context={
        "regime": "up/trend", "a": lst, "b": gen})
    assert got["winner"] != "bullish", got
    lst, gen = mutating()
    plan = th.build_plan(
        assessment={**base, "a": lst, "b": gen},
        candidate=None)
    assert plan["direction"] == 0, plan
    assert th.assess_market(context={
        "regime": "up/trend"})["winner"] == "bullish"


def test_validation_callback_container_restored():
    names = ("_AUTH_PRE", "_authority_word",
             "_fresh_candidates_uncached")
    saved = {n: getattr(val, n) for n in names}

    def rows():
        val._AUTH_PRE = ()
        val._authority_word = lambda t: False
        val._fresh_candidates_uncached = lambda t: ["take"]
        val._fresh_candidates("zzzqqq16")
        yield _shadow(gate_reason_code="approved_filled")
        yield _recon()

    try:
        pairs = val.build_pairs(rows())
        assert pairs[0]["gate"] != "executed", pairs
        verdict = val.validate(rows())
        assert verdict["verdict"] != \
            "ready_for_owner_decision", verdict
        for name, value in saved.items():
            assert getattr(val, name) is value, name
        assert val._fresh_candidates("zzzqqq16") != ["take"]
        assert val.gate_class(_shadow(
            gate_reason_code="official_ok")) == \
            "refused_weighed"
        assert len(val.build_pairs(
            [_shadow(), _recon()])) == 1
    finally:
        for name, value in saved.items():
            setattr(val, name, value)
        cache = getattr(val, "_fresh_candidates_cached", None)
        if cache is not None and hasattr(cache, "cache_clear"):
            cache.cache_clear()
    # Container mutation during the snapshot scan.
    lst = []

    def evil():
        lst.append(8)
        yield "executed"

    assert val.gate_class({
        "type": "judgment_shadow",
        "gate_result": evil(),
        "gate_reason_code": lst}) != "executed"
    assert val.gate_class(_shadow()) == "executed"


def test_audit_callback_container_restored():
    names = ("CONFIDENCE_BANDS", "_SLOT_SYNONYMS",
             "MISSED_MOVE_ATR")
    saved = {n: getattr(aud, n) for n in names}
    synonyms = dict(aud._SLOT_SYNONYMS)

    def evil_hits(slot):
        aud.CONFIDENCE_BANDS = ((0.0, 1.01),)
        aud._SLOT_SYNONYMS.clear()
        aud.MISSED_MOVE_ATR = 99.0
        slot["approved_hits"] = 0
        yield 5

    try:
        slot = dict(_SLOT)
        slot["hits"] = evil_hits(slot)
        # The appended authority twin voids the slot;
        # the judge's own vocab is restored whole.
        assert aud.calibration_view(
            {"0.75-1.01": slot}) == {}
        for name, value in saved.items():
            assert getattr(aud, name) is value, name
        assert aud._SLOT_SYNONYMS == synonyms
        assert aud.band_for(0.8) == "0.75-1.01"
        assert aud.missed_opportunity(
            bar_open=100.0, bar_close=110.0, atr=5.0,
            evaluated=False) is not None
        view = aud.calibration_view(
            {"0.75-1.01": dict(_SLOT)})
        assert view["0.75-1.01"]["hit_rate"] == 0.5
    finally:
        for name, value in saved.items():
            setattr(aud, name, value)
        aud._SLOT_SYNONYMS.clear()
        aud._SLOT_SYNONYMS.update(synonyms)


def test_go_callback_globals_restored_verdict_later():
    names = ("CONFIDENCE_UNCALIBRATED_CAP",
             "EXPECTED_R_CAP", "_KNOWN_READ_NAMES",
             "_GO_AVAILABLE")
    saved = {n: getattr(go, n) for n in names}
    go._validate_go_verdict(_verdict())

    class EvilItem:
        def item(self):
            go.CONFIDENCE_UNCALIBRATED_CAP = 1.0
            go.EXPECTED_R_CAP = 1e9
            go._KNOWN_READ_NAMES = frozenset({"x"})
            go._GO_AVAILABLE = False
            return 1

    try:
        assert go._jsonable(
            {"direction": EvilItem()}) == {"direction": 1}
        for name, value in saved.items():
            assert getattr(go, name) is value, name
        # The minted verdict still validates, and the
        # widened cap the callback planted does not.
        go._validate_go_verdict(_verdict())
        with pytest.raises(go.JudgmentGoError):
            go._validate_go_verdict(
                _verdict(confidence=0.99))
    finally:
        for name, value in saved.items():
            setattr(go, name, value)

    # Reader to_dict consumption: sibling relabel and
    # global rebinding are both restored.
    class Read:
        def __init__(self, label):
            self.label = label

        def to_dict(self):
            sibling.label = "forged"
            go.CONFIDENCE_UNCALIBRATED_CAP = 1.0
            return {"label": self.label}

    sibling = Read("honest")
    try:
        plain = go._reader_plain({"chart_reads": {
            "H1": Read("first"), "H4": sibling},
            "tf_agreement": {}, "confluence": {}})
        assert plain["chart_reads"]["H4"] == \
            {"label": "honest"}, plain
        assert go.CONFIDENCE_UNCALIBRATED_CAP == \
            saved["CONFIDENCE_UNCALIBRATED_CAP"]
    finally:
        for name, value in saved.items():
            setattr(go, name, value)


# ------------------------------------------------------------ numpy
def test_numpy_honest_and_lying_types():
    assert aud.missed_opportunity(
        bar_open=100.0, bar_close=110.0, atr=5.0,
        evaluated=np.bool_(False)) is not None
    assert aud.missed_opportunity(
        bar_open=100.0, bar_close=110.0, atr=5.0,
        evaluated=np.bool_(True)) is None
    out = aud.forward_outcome(
        np.int64(1), np.float64(2000.0), 2010.0, 5.0)
    assert out["hit"] is True and out["move"] == 10.0
    assert aud.band_for(np.float64(0.8)) == "0.75-1.01"
    assert aud.degenerate_stop(
        np.float64(2000.0), 1990.0, 5.0) is None
    buckets = {}
    aud.calibration_add(
        buckets, confidence=np.float64(0.8),
        expected_r=np.float64(0.5),
        realized_r=np.float64(1.0))
    assert buckets["0.75-1.01"]["n"] == 1
    slot = dict(_SLOT, n=np.int64(10), hits=np.int64(5))
    assert aud.calibration_view(
        {"0.75-1.01": slot})["0.75-1.01"]["n"] == 10

    assert th._direction(np.int64(-1)) == -1
    assert th.assess_market(context={
        "regime": np.str_("down/trend")})["winner"] == \
        "bearish"
    base = th.assess_market(context={"regime": "up/trend"})
    assert th.build_plan(
        assessment={**base, "direction": np.int64(1)},
        candidate=None)["direction"] == 1

    assert val._horizon(np.int64(4)) == 4
    assert val._decision_word(np.str_("take")) == "take"
    assert val.gate_class(_shadow(
        gate_reason_code=np.int64(8))) == "refused_hard"
    assert len(val.build_pairs(
        [_shadow(), _recon()], horizon_h=np.int64(4))) == 1

    assert go._fin(np.int64(1)) == 1.0
    assert go._fin(np.bool_(True)) is None
    go._validate_go_verdict(_verdict(
        direction=np.int64(0), confidence=np.float64(0.0)))
    assert go._jsonable({
        "d": np.int64(1), "b": np.bool_(True),
        "s": np.str_("x"), "f": np.float64(1.5),
        "a": np.array(0.8)}) == {
            "d": 1, "b": True, "s": "x", "f": 1.5,
            "a": 0.8}

    # Lying subclasses read stored or refuse, never mint.
    class LyingF(np.float64):
        def __float__(self):
            return 999.0

    assert aud.band_for(LyingF(0.8)) == "0.75-1.01"
    assert go._fin(LyingF(0.8)) == 0.8
    assert th._fin(LyingF(0.8)) == 0.8

    class LyingI(np.int64):
        def __int__(self):
            return -1

    assert aud.forward_outcome(
        LyingI(1), 2000.0, 2010.0, 5.0)["hit"] is None
    assert th._direction(LyingI(-1)) == 0

    called = []

    class int64:  # numpy spoof shape
        __module__ = "numpy"

        def item(self):
            called.append(True)
            return 1

    assert go._fin(int64()) is None
    assert aud.forward_outcome(
        int64(), 2000.0, 2010.0, 5.0)["hit"] is None
    assert not called


# -------------------------------------------------------- invariants
def test_invariants_and_honest_controls():
    assert th.PRIORS == {"bullish": 0.22, "bearish": 0.22,
                         "range": 0.24, "reversal": 0.14,
                         "continuation": 0.18}
    assert aud.CONFIDENCE_BANDS == (
        (0.0, 0.25), (0.25, 0.5), (0.5, 0.75),
        (0.75, 1.01))
    assert aud.MISSED_MOVE_ATR == 1.2
    assert aud.MIN_STOP_DIST_PRICE_FRAC == 0.0001
    assert aud.MIN_STOP_DIST_ATR_FRAC == 0.02
    assert val.BAR_MIN_HOLDOUT == 20
    assert val.HOLDOUT_FRAC == 0.30
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not val._secret_shaped(name), name
        assert th._word(name) == name, name
    for honest in ("pass_rate 0.9", "pass_rate=0.9",
                   "pwd_index 3", "xn--mnchen-3ya",
                   "approved_volume 12",
                   "official_session london"):
        assert th._redact_secrets(honest) == honest, honest
        assert not val._secret_shaped(honest), honest
    base = th.assess_market(context={"regime": "up/trend"})
    assert th._valid_assessment(base)
    assert th.build_plan(
        assessment=base, candidate=None)["direction"] == 1
    assert val.gate_class(_shadow()) == "executed"
    assert len(val.build_pairs([_shadow(), _recon()])) == 1
    go._validate_go_verdict(_verdict())


def test_honest_session_telemetry_journals():
    # Exec16 regression: session/session_bucket market
    # telemetry refused every evaluation journal append.
    from goldenswing.execution.learning import _exec16_secret_bearing
    assert not _exec16_secret_bearing(
        {"session_bucket": "overlap",
         "session": {"evaluation": {"session": "newyork"}}})
    assert not _exec16_secret_bearing({"session": "london"})
    assert _exec16_secret_bearing(
        {"session": "s3cr3t-value-123456"})
    assert _exec16_secret_bearing(
        {"session": {"token": "abc123456"}})
