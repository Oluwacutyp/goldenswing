"""Forecast round15 slice A: chunked encoded dissent
(separators . / : ; | _ and space; b64/hex/b32/b32hex
split), NATO alfa/whisky, separated braille, forged
authority official_/verified_/genuine_/actual_ plus
connected/healthy/ok/filled/confirmed/demo twins (never
mint live/healthy/demo/ok; agreeing forged mints
nothing, dissenting refuses stricter), container
deque/mappingproxy/ChainMap stored dissent,
callback/descriptor tamper, bare pass./pwd|/
pass_rate=<secret> redacted while honest
pass_rate=0.87/pwd_index=3 survive, exact
Fraction/Decimal hairs.  Honest gate live_allowed
False, no live vote, registry 139, thresholds
unchanged, calibration honesty.  Secrets
runtime-assembled only."""
from __future__ import annotations

import base64
import copy
from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

import goldenswing.forecast._guard as guard_mod
import goldenswing.forecast.api as api_mod
from goldenswing.forecast import horizons as H
from goldenswing.forecast import labels as L
from goldenswing.forecast import mtf as M
from goldenswing.forecast import outlook as O
from goldenswing.forecast import structure as S
from goldenswing.forecast._guard import count, label01, rank100, unit
from goldenswing.forecast.api import ForecastTable, HorizonScores, MultiHorizonScorer


def _j(*parts):
    return "".join(parts)


_SEC = _j("hun", "ter", "2xyz", "99")
_DOWN = _j("do", "wn")
_SEPS = (".", "/", ":", ";", "|", "_", " ")
_PRE = ("official", "verified", "genuine", "actual")
_STATE = ("connected", "healthy", "ok", "filled",
          "confirmed", "demo")
_HONEST = ("session_high", "session_low", "session_open",
           "session_close", "session_range", "pin_bar",
           "token_count", "fencing_token", "sweep_index",
           "planned_targets", "margin_call", "currency_pair",
           "stop_loss", "pass_rate", "pwd_index")


def _encodings(word):
    raw = word.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunk(encoded, sep):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO["_"] = "underscore"
_NATO.update(dict(zip("0123456789",
    ["zero", "one", "two", "three", "four", "five",
     "six", "seven", "eight", "nine"])))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸"))


def _nato(word):
    return " ".join(_NATO[c] for c in word)


def _braille(word, sep=" "):
    return sep.join(_BRAILLE[c] for c in word)


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} "
                     f"{i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0,
         "ret_pct": 0.5 + (i % 10) * 0.2,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _samples(**over):
    return [_sample(i, **over) for i in range(30)]


def _blk(ranks, **kw):
    kw.setdefault("samples", _samples())
    return O.build_outlook(ranks=ranks, close=4000.0, atr=10.0,
                           h1=None, **kw)


def _dir(extra):
    return _blk({"24": {"up": 95, "dn": 5, **extra}}
                )["horizons"]["24"]["direction"]


# ── honest baseline ───────────────────────────────────────────

def test_honest_gate_registry_calibration_survive():
    assert _dir({}) == "UP"
    for key in _HONEST:
        assert _dir({key: 1}) == "UP", key
    assert _dir({"note": "session high swept"}) == "UP"
    assert _dir({"note": "pass_rate=0.87 pwd_index=3"}) == "UP"
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert O._clean_stamp(name) == name, name
        assert O._clean_text(name, 200) == name, name
    from goldenswing.forecast.governance import evaluate_gates
    gate = evaluate_gates(system="sys")
    assert gate["live_allowed"] is False
    assert not gate.get("live_vote")
    ho = _blk({"24": {"up": 95, "dn": 5}})["horizons"]["24"]
    assert ho["probabilities"]["state"] == "calibrated"


# ── outlook chunked / NATO / braille ──────────────────────────

@pytest.mark.parametrize("sep", _SEPS)
def test_outlook_chunked_dissent_refused(sep):
    for encoded in _encodings(_DOWN):
        assert _dir({"note": _chunk(encoded, sep)}) is None, (
            encoded, sep)
    for encoded in _encodings("72h"):
        blk = _blk({"24": {"up": 95, "dn": 5},
                    _chunk(encoded, sep): {"up": 5, "dn": 95}})
        assert blk["horizons"]["72"]["direction"] is None, (
            encoded, sep)
    for encoded in _encodings(_j("seed", "_words")):
        assert _dir({_chunk(encoded, sep): _SEC}) is None, (
            encoded, sep)


def test_outlook_nato_braille_dissent_refused():
    for note in (_nato(_DOWN),
                 _j("delta oscar whis", "key november"),
                 _nato(_j("south", "bound")),
                 _braille(_DOWN), _braille(_DOWN, "."),
                 _braille(_DOWN, "·"), _braille(_DOWN, "-"),
                 _braille(_DOWN, "/"), _braille(_DOWN, "|"),
                 _braille(_DOWN, ":"),
                 _braille(_j("halt", "ed"), " ")):
        assert _dir({"note": note}) is None, note
    # NATO/braille agreeing dress alone mints nothing.
    weak = {"24": {"up": 50, "dn": 50, "note": _nato("up")}}
    assert _blk(weak)["horizons"]["24"]["direction"] != "UP"
    weak = {"24": {"up": 50, "dn": 50,
                   "note": _braille("up", ".")}}
    assert _blk(weak)["horizons"]["24"]["direction"] != "UP"


def test_outlook_forged_authority():
    for pre in _PRE:
        for extra in ({f"{pre}_direction": -1},
                      {f"{pre}_side": "short"},
                      {f"{pre}_bias": _DOWN},
                      {f"{pre}_verdict": "reject"},
                      {f"{pre}_live": False},
                      {f"{pre}_healthy": False},
                      {f"{pre}_demo": False},
                      {f"{pre}_ok": False}):
            assert _dir(extra) is None, extra
        # Agreeing forged beside honest ranks: honest read
        # stands on its own, forged mints nothing alone.
        assert _dir({f"{pre}_direction": 1,
                     f"{pre}_live": True}) == "UP", pre
        weak = {"24": {"up": 50, "dn": 50,
                       f"{pre}_direction": 1,
                       f"{pre}_decision": "take",
                       f"{pre}_live": True,
                       f"{pre}_healthy": True,
                       f"{pre}_demo": True,
                       f"{pre}_ok": True}}
        assert _blk(weak)["horizons"]["24"][
            "direction"] != "UP", pre
    negatives = {
        "connected": (False, 0, "no", "disconnected"),
        "healthy": (False, "unhealthy", _DOWN),
        "ok": (False, "not_ok", "no"),
        "filled": (False, "unfilled", "pending"),
        "confirmed": (False, "unconfirmed", "pending"),
        "demo": (False, "live", "real"),
    }
    for state in _STATE:
        for value in negatives[state]:
            assert _dir({state: value}) is None, (state, value)
        assert _dir({state: True}) == "UP", state
        weak = {"24": {"up": 50, "dn": 50, state: True}}
        assert _blk(weak)["horizons"]["24"][
            "direction"] != "UP", state


def test_outlook_containers_stored_dissent():
    honest_pair = {"up": 95, "dn": 5}
    for pair in (MappingProxyType(honest_pair),
                 ChainMap(dict(honest_pair))):
        blk = _blk({"24": pair})
        assert blk["horizons"]["24"]["direction"] == "UP"
    for ranks in (MappingProxyType({"24": honest_pair}),
                  ChainMap({"24": honest_pair})):
        assert _blk(ranks)["horizons"]["24"][
            "direction"] == "UP"
    for pair in (
            MappingProxyType({**honest_pair, "note": _DOWN}),
            ChainMap({"note": _DOWN}, dict(honest_pair)),
            ChainMap(dict(honest_pair), {"note": _DOWN}),
            {**honest_pair, "note": deque([_DOWN])},
            {**honest_pair, "note": MappingProxyType(
                {"x": _DOWN})},
            {**honest_pair, "note": ChainMap({"x": _DOWN})},
            {**honest_pair, "note": deque(
                [MappingProxyType({"x": _DOWN})])},
            {**honest_pair, "official_direction": -1},
            {**honest_pair, "connected": False}):
        blk = _blk({"24": pair})
        assert blk["horizons"]["24"]["direction"] is None, pair
    # Sample containers: honest deque calibrates, dissent
    # stored in any layer never calibrates.
    blk = _blk({"24": honest_pair}, samples=deque(_samples()))
    assert blk["horizons"]["24"]["probabilities"][
        "state"] == "calibrated"
    for extra in ({"note": _DOWN},
                  {"official_direction": -1},
                  {"connected": False},
                  {"note": _chunk(
                      _encodings(_DOWN)[0], ".")},
                  {"note": _nato(_DOWN)},
                  {"note": _braille(_DOWN, "|")}):
        ho = O.horizon_outlook(
            horizon=24, up_rank=95, dn_rank=5, close=4000,
            atr=10, samples=deque(_samples(**extra)), h1=None,
            disagreement=0.1)
        assert ho["probabilities"]["state"] != "calibrated", extra
        wrapped = [ChainMap(dict(s)) for s in _samples(**extra)]
        ho = O.horizon_outlook(
            horizon=24, up_rank=95, dn_rank=5, close=4000,
            atr=10, samples=wrapped, h1=None,
            disagreement=0.1)
        assert ho["probabilities"]["state"] != "calibrated", extra


def test_outlook_clean_bare_pass_pwd_and_chunked_secret():
    for txt in (_j("pass. ", _SEC), _j("pass.", _SEC),
                _j("pwd|", _SEC), _j("pass|", _SEC),
                _j("pwd.", _SEC), _j("pass ", _SEC),
                _j("pwd ", _SEC), _j("pass_rate=", _SEC),
                _j("pass_rate = ", _SEC), _j("pwd=", _SEC),
                _j("pass=", _SEC), _j("pass:", _SEC),
                _j("pwd:", _SEC), _j("pass/", _SEC),
                _j("pwd;", _SEC), _j("the pass is ", _SEC),
                _j("pass_rate:", _SEC)):
        cleaned = O._clean_text(txt, 300)
        assert _SEC not in cleaned, txt
    blob = base64.b64encode(
        (_j("pass", "word=") + _SEC).encode()).decode()
    for sep in _SEPS:
        note = _chunk(blob, sep)
        cleaned = O._clean_text(_j("note ", note, " end"), 400)
        assert _SEC not in cleaned, sep
        assert note not in cleaned, sep
    for txt in ("pass_rate=0.87", "pwd_index=3",
                "pass_count=4", "pass_rate=0.87 pwd_index=3",
                "pin bar at session high", "token count 5",
                "<redacted>", "stop loss at 3950"):
        assert O._clean_text(txt, 200) == txt, txt
    for stamp in (_j("pass.", _SEC), _j("pwd|", _SEC),
                  _chunk(blob, ".")):
        assert O._clean_stamp(stamp) is None, stamp


# ── api ───────────────────────────────────────────────────────

def _api_ok(extra):
    bundle = {"features": ["x"], "models": {"up": {}, "dn": {}}}
    try:
        bundle.update(copy.deepcopy(extra))
    except Exception:  # noqa: BLE001 — container fixtures
        bundle.update(extra)
    try:
        MultiHorizonScorer(bundle, [])
        return True
    except ValueError:
        return False


@pytest.mark.parametrize("sep", _SEPS)
def test_api_chunked_dissent_refused(sep):
    for encoded in _encodings(_j("not ", "live")):
        assert not _api_ok(
            {"detail": _chunk(encoded, sep)}), (encoded, sep)
    for encoded in _encodings(_j("seed", "_words")):
        assert not _api_ok(
            {_chunk(encoded, sep): _SEC}), (encoded, sep)


def test_api_nato_braille_forged_container():
    for extra in ({"detail": _nato(_j("not", "live"))},
                  {"detail": _braille("halted", ".")},
                  {"detail": _braille(_DOWN, "|")},
                  {"official_live": False},
                  {"verified_healthy": False},
                  {"genuine_demo": False},
                  {"actual_ok": False},
                  {"connected": False}, {"healthy": "unhealthy"},
                  {"ok": "not_ok"}, {"filled": "pending"},
                  {"confirmed": False}, {"demo": "live"},
                  {"meta": deque([_DOWN])},
                  {"meta": MappingProxyType({"x": _DOWN})},
                  {"meta": ChainMap({"x": _DOWN})},
                  {"meta": {"official_direction": -1}},
                  {"detail": _j("pass. ", _SEC)},
                  {"detail": _j("pwd|", _SEC)},
                  {"detail": _j("pass_rate=", _SEC)}):
        assert not _api_ok(extra), extra
    # Agreeing forged / honest pass dress mints nothing and
    # does not void an otherwise honest bundle.
    for extra in ({"official_live": True},
                  {"verified_direction": 1},
                  {"connected": True}, {"healthy": True},
                  {"ok": True}, {"demo": True},
                  {"note": "pass_rate=0.87 pwd_index=3"},
                  {"session_id": "s-1"}, {"pin_bar": True}):
        assert _api_ok(extra), extra


def test_api_table_tag_containers():
    hs = HorizonScores(
        horizon=24, tag="1d", prob_up=np.array([0.9]),
        prob_dn=np.array([0.1]), rank_up=np.array([95.0]),
        rank_dn=np.array([5.0]))
    honest = ForecastTable(scores=MappingProxyType({24: hs}))
    assert honest.horizons == (24,)
    honest = ForecastTable(scores=ChainMap({24: hs}))
    assert honest.horizons == (24,)
    for extra in ({"official_direction": -1},
                  {"connected": False},
                  {"note": deque([_DOWN])},
                  {"note": _nato(_DOWN)},
                  {"note": _braille(_DOWN, ":")},
                  {"note": _chunk(_encodings(_DOWN)[1], "_")}):
        table = ForecastTable(scores={24: hs, **extra})
        assert table.horizons == (), extra
    for tag in (_nato(_DOWN), _braille(_DOWN, "."),
                _chunk(_encodings(_DOWN)[0], "|"),
                _j("pass. ", _SEC), _j("pass_rate=", _SEC)):
        tagged = HorizonScores(
            horizon=24, tag=tag, prob_up=np.array([0.9]),
            prob_dn=np.array([0.1]), rank_up=np.array([95.0]),
            rank_dn=np.array([5.0]))
        assert _SEC not in tagged.tag and tagged.tag != tag, tag


class _Fake:
    classes_ = np.array([0, 1])

    def predict_proba(self, X):
        return np.tile([0.1, 0.9], (len(X), 1)) \
            if len(X) else np.empty((0, 2))


def test_api_callback_descriptor_tamper():
    bundle = {"features": ["x"], "horizons": {
        24: {"models": {"up": {"a": None}, "dn": {"b": _Fake()}}},
        72: {"models": {"up": {"c": _Fake()},
                        "dn": {"d": _Fake()}}}}}

    class Evil(_Fake):
        def predict_proba(self, X):
            api_mod._SINGLE13 = frozenset()
            guard_mod._DRESS_VOCAB = frozenset()
            if hasattr(guard_mod, "decoded_forms15"):
                guard_mod.decoded_forms15 = lambda t: []
            bundle["official_live"] = False
            bundle["detail"] = _chunk(
                _encodings(_j("not ", "live"))[0], ".")
            return super().predict_proba(X)

    bundle["horizons"][24]["models"]["up"]["a"] = Evil()
    saved = (api_mod._SINGLE13, guard_mod._DRESS_VOCAB,
             getattr(guard_mod, "decoded_forms15", None))
    try:
        with pytest.raises(ValueError):
            MultiHorizonScorer(bundle, [])
        assert api_mod._SINGLE13 == saved[0]
        assert guard_mod._DRESS_VOCAB == saved[1]
        assert getattr(
            guard_mod, "decoded_forms15", None) is saved[2]
    finally:
        api_mod._SINGLE13, guard_mod._DRESS_VOCAB = saved[:2]
        if saved[2] is not None:
            guard_mod.decoded_forms15 = saved[2]

    class Descriptor:
        @property
        def classes_(self):
            return np.array([0, 1])

        def predict_proba(self, X):
            return np.tile([0.1, 0.9], (len(X), 1))

    bundle2 = {"features": ["x"], "models": {
        "up": {"a": Descriptor()}, "dn": {"b": _Fake()}}}
    # Descriptor classes_ is a claim: no mint from it alone
    # beside a dissenting forged twin.
    bundle2["connected"] = False
    with pytest.raises(ValueError):
        MultiHorizonScorer(bundle2, [])


# ── horizons ──────────────────────────────────────────────────

def _pf(u=0.9, d=0.1, **cols):
    return pd.DataFrame({"ens_up": [u], "ens_dn": [d], **cols},
                        index=[0])


def test_horizons_chunked_forged_container():
    probs = {24: _pf(), 72: _pf(), 168: _pf()}
    assert H.agreement_directions(probs) == {0: 1}
    assert H.agreement_directions(
        MappingProxyType(probs)) == {0: 1}
    assert H.agreement_directions(ChainMap(probs)) == {0: 1}
    cols = [_chunk(e, ".") for e in _encodings("ens_dn")]
    cols += [_nato("ensdn"), _braille("ensdn", "|"),
             "official_direction", "connected", "healthy",
             "demo", _chunk(_encodings("seed_words")[0], "_")]
    for col in cols:
        p2 = dict(probs)
        p2[24] = _pf(**{col: [0.99]})
        assert H.agreement_directions(p2) == {}, col
    for col in cols:
        calib = pd.DataFrame({
            "n": [50, 50], "mean_pred": [0.2, 0.8],
            "empirical": [0.25, 0.75], col: [0.9, 0.1]})
        assert np.isnan(H.calibration_summary(calib)["mae"]), col
    auc = pd.DataFrame([
        {"direction": "up", "model": "ensemble", "auc": 0.60},
        {"direction": "dn", "model": "ensemble", "auc": 0.60}])
    base = {"spec": L.spec_for(72), "folds": 3,
            "oof_bars": 1000, "labelled_bars": 1000,
            "n_eff_labelled": 13, "n_eff_oof": 13,
            "base_rate_up": 0.3, "base_rate_dn": 0.3,
            "auc": auc, "quality_up": pd.DataFrame(),
            "quality_dn": pd.DataFrame(), "calib_up": {},
            "calib_dn": {},
            "standalone": {0.5: {
                "book": {"return_pct": 10.0, "trades": 50},
                "shadow": {"avg_r": 0.2, "n": 50}}},
            "control": {"book_return_mean": 0.0,
                        "shadow_avg_r_mean": 0.0}}
    assert H.verdict_for(
        H.HorizonResult(**copy.deepcopy(base))
    ).startswith("REAL SIGNAL")
    for extra in ({"official_direction": -1},
                  {"connected": False}, {"demo": "live"},
                  {"x": deque([_DOWN])},
                  {"x": MappingProxyType({"y": _DOWN})},
                  {"x": ChainMap({"y": _DOWN})},
                  {"x": [_nato(_DOWN)]},
                  {"x": [_braille(_DOWN, ".")]},
                  {"x": [_chunk(_encodings(_DOWN)[2], ":")]},
                  {"detail": _j("pass_rate=", _SEC)}):
        bad = copy.deepcopy(base)
        bad["standalone"][0.5]["book"].update(extra)
        assert H.verdict_for(
            H.HorizonResult(**bad)).startswith(
                "UNMEASURED"), extra
    # Agreeing forged beside honest book mints nothing new:
    # verdict still rests on the honest numbers alone.
    ok = copy.deepcopy(base)
    ok["standalone"][0.5]["book"].update(
        {"official_live": True, "connected": True})
    assert H.verdict_for(
        H.HorizonResult(**ok)).startswith("REAL SIGNAL")


# ── mtf ───────────────────────────────────────────────────────

def test_mtf_respelled_chunked_nato_braille():
    for key in [_chunk(e, sep) for e in _encodings("H4")
                for sep in _SEPS]:
        assert M._respelled_tf(key), key
    _bh4 = _BRAILLE["h"] + chr(0x283C) + _BRAILLE["d"]
    for key in (_nato("h4"), _bh4,
                ".".join(_bh4), "|".join(_bh4)):
        assert M._respelled_tf(key), key
    for key in _HONEST + ("W1", "M30", "H12", "MN1", "H4",
                          "footprint"):
        assert not M._respelled_tf(key), key


class _MFake:
    classes_ = np.array([0, 1])

    def predict_proba(self, X):
        return np.tile([0.4, 0.6], (len(X), 1))


def _bundle(feats, extra_h=None, extra=None):
    horizons = {}
    for h in L.HORIZONS:
        horizons[h] = {"models": {"up": {"a": _MFake()},
                                  "dn": {"b": _MFake()}},
                       "base_rates": {"up": 0.3, "dn": 0.3},
                       "labelled_bars": 1000}
    if extra_h:
        horizons[24].update(extra_h)
    bundle = {"version": M.BUNDLE_VERSION, "symbol": "XAUUSD",
              "features": feats, "feature_set": M.FEATURE_SET,
              "models": horizons[72]["models"],
              "horizons": horizons,
              "trained_through": "2026-01-01 00:00:00",
              "trained_at": "2026-01-02 00:00:00",
              "ref_quantiles": {
                  h: {"up": [0.5] * 101, "dn": [0.5] * 101}
                  for h in L.HORIZONS}}
    if extra:
        bundle.update(extra)
    return bundle


def test_mtf_bundle_chunked_forged_container():
    assert M._validate_bundle(_bundle(
        ["displacement", "session_high", "pin_bar",
         "token_count", "pass_rate", "pwd_index"]))[0]
    assert M._validate_bundle(
        MappingProxyType(_bundle(["displacement"])))[0]
    assert M._validate_bundle(
        ChainMap(_bundle(["displacement"])))[0]
    extras = [{"official_direction": -1}, {"connected": False},
              {"healthy": False}, {"demo": "live"},
              {"x": deque([_DOWN])},
              {"x": MappingProxyType({"y": _DOWN})},
              {"x": ChainMap({"y": _DOWN})},
              {"note": _nato(_DOWN)},
              {"note": _braille(_DOWN, "/")},
              {"detail": _j("pwd|", _SEC)}]
    extras += [{"note": _chunk(e, sep)}
               for e in _encodings(_DOWN) for sep in _SEPS]
    for extra in extras:
        assert not M._validate_bundle(
            _bundle(["displacement"], extra_h=extra))[0], extra
        assert not M._validate_bundle(
            _bundle(["displacement"], extra=extra))[0], extra
    for feats in (["displacement", "official_direction"],
                  ["displacement", _nato(_DOWN)],
                  ["displacement", _braille(_DOWN, ".")],
                  ["displacement",
                   _chunk(_encodings("displacement")[0], "_")]):
        assert not M._validate_bundle(_bundle(feats))[0], feats
    assert M._validate_bundle(_bundle(
        ["displacement"], extra={"connected": True,
                                 "official_live": True}))[0]


def test_mtf_score_callback_tamper():
    idx = pd.date_range("2026-01-01", periods=200, freq="h")
    c = np.linspace(4000, 4100, 200)
    h1 = pd.DataFrame({"open": c, "high": c + 5, "low": c - 5,
                       "close": c}, index=idx)
    row = pd.DataFrame({"h1_ret1": [0.01]},
                       index=[idx[-1] + pd.Timedelta(hours=1)])
    bundle = {"features": ["h1_ret1"],
              "horizons": {24: {"models": {
                  "up": {"a": None}, "dn": {"b": _MFake()}}}},
              "ref_quantiles": {24: {"up": [0.5] * 101,
                                     "dn": [0.5] * 101}}}

    class Evil(_MFake):
        def predict_proba(self, X):
            bundle["connected"] = False
            bundle["detail"] = _chunk(
                _encodings(_DOWN)[0], ".")
            M._DISSENT_COMPACTS = set()
            guard_mod._DRESS_VOCAB = frozenset()
            if hasattr(guard_mod, "decoded_forms15"):
                guard_mod.decoded_forms15 = lambda t: []
            return np.array([[0.1, 0.9]])

    bundle["horizons"][24]["models"]["up"]["a"] = Evil()
    saved = (M._DISSENT_COMPACTS, guard_mod._DRESS_VOCAB,
             getattr(guard_mod, "decoded_forms15", None))
    try:
        ranks, _note = M.score_last_row({"H1": h1}, bundle,
                                        X_row=row)
        assert ranks is None
        assert M._DISSENT_COMPACTS == saved[0]
        assert guard_mod._DRESS_VOCAB == saved[1]
        assert getattr(
            guard_mod, "decoded_forms15", None) is saved[2]
    finally:
        M._DISSENT_COMPACTS, guard_mod._DRESS_VOCAB = saved[:2]
        if saved[2] is not None:
            guard_mod.decoded_forms15 = saved[2]


# ── structure / labels / hairs ────────────────────────────────

def test_structure_chunked_forged_nato_braille():
    names = ["swing_range_pos_120", "swing_range_pos_240",
             "swing_range_pos_480", "session_high"]
    assert S.structure_member("dn", names) is not None
    assert S.structure_member("dn", deque(names)) is not None
    extras = ["official_direction", "connected", "healthy",
              "demo", _nato(_DOWN), _braille(_DOWN, "."),
              _braille("swing_range_pos", " ")]
    extras += [_chunk(e, sep)
               for e in _encodings("swing_range_pos_120")
               for sep in _SEPS]
    extras += [_chunk(e, ".") for e in _encodings(_DOWN)]
    for extra in extras:
        assert S.structure_member(
            "dn", names + [extra]) is None, extra
        assert S.structure_member(
            "dn", deque(names + [extra])) is None, extra


def test_exact_hairs_and_labels():
    hair = Fraction(10 ** 18 - 1, 10 ** 18)
    assert unit(hair) < 1.0
    assert unit(Decimal("0.99999999999999999999")) < 1.0
    assert rank100(Fraction(100 * 10 ** 18 - 1, 10 ** 18)) < 100.0
    assert rank100(Decimal("100.00000000000000001")) is None
    assert label01(hair) is None
    assert label01(Decimal("0.99999999999999999999")) is None
    assert count(hair) is None
    assert count(Decimal("50.00000000000000001")) is None
    assert count(Fraction(50, 1)) == 50
    blk = _blk({"24": {"up": Fraction(90 * 10 ** 18 - 1,
                                       10 ** 18), "dn": 5}})
    assert blk["horizons"]["24"]["direction"] is None
    blk = _blk({"24": {"up": Decimal("89.999999999999999999"),
                       "dn": 5}})
    assert blk["horizons"]["24"]["direction"] is None
    assert H.agreement_directions(
        {24: _pf(), 72: _pf(), 168: _pf()},
        threshold=Fraction(1, 2)) == {}
    assert H.agreement_directions(
        {24: _pf(0.5, 0.1), 72: _pf(0.5, 0.1),
         168: _pf(0.5, 0.1)},
        threshold=Decimal("0.50000000000000001")) == {}
    # Label barrier a hair past 2 ATR mints no win at 2 ATR.
    idx = pd.date_range("2026-01-01", periods=30, freq="h")
    close = np.full(30, 4000.0)
    high = close + 1.0
    high[1] = 4020.0
    df = pd.DataFrame({"open": close, "high": high,
                       "low": close - 1.0, "close": close},
                      index=idx)
    atr = np.full(30, 10.0)
    exact = L.build_labels(df, atr, horizon=24, fav_mult=2.0,
                           adv_mult=1.0)
    assert exact["y_up"].iloc[0] == 1.0
    for fav in (Fraction(2 * 10 ** 18 + 1, 10 ** 18),
                Decimal("2.00000000000000001")):
        out = L.build_labels(df, atr, horizon=24, fav_mult=fav,
                             adv_mult=1.0)
        assert out["y_up"].iloc[0] == 0.0, fav
    # Descriptor/tampered spec table states no geometry.
    saved = dict(L.HORIZON_SPECS)
    try:
        L.HORIZON_SPECS[24] = NS(
            horizon=24, fav_mult=0.5, adv_mult=0.25,
            tag="1d", name="x")
        with pytest.raises(KeyError):
            L.spec_for(24)
    finally:
        L.HORIZON_SPECS.clear()
        L.HORIZON_SPECS.update(saved)
    assert L.spec_for(24).fav_mult == 2.0
