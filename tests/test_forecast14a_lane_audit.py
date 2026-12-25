"""Forecast round14 slice A: degenerate confusable/encoded/
container TOCTOU dressed dissent, synonym twins, Fraction
hairs and secrets in forecast core/api/outlook/horizons/
structure/mtf.  Fixtures are runtime-assembled only.
Honest forecast works; the live gate stays blocked with no
evidence; honest names + 139 registry names survive."""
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
_SOUTH = _j("south", "bound")
_NORTH = _j("north", "bound")
_HALT = _j("hal", "ted")
_DOWN = _j("do", "wn")
_HONEST = ("session_high", "session_low", "session_open",
           "session_close", "session_range", "pin_bar",
           "token_count", "fencing_token", "sweep_index",
           "planned_targets", "margin_call", "currency_pair",
           "stop_loss")


def _b85(text):
    return base64.b85encode(text.encode()).decode()


def _a85(text):
    return base64.a85encode(text.encode()).decode()


def _bin(text):
    return " ".join(format(b, "08b") for b in text.encode())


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

def test_honest_forecast_works_gate_blocked_registry_survives():
    assert _dir({}) == "UP"
    for key in _HONEST:
        assert _dir({key: 1}) == "UP", key
    assert _dir({"note": "session high swept"}) == "UP"
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert O._clean_stamp(name) == name, name
        assert O._clean_text(name, 200) == name, name
    from goldenswing.forecast.governance import evaluate_gates
    assert evaluate_gates(system="sys")["live_allowed"] is False


# ── outlook: synonym / encoded / container dissent ────────────

@pytest.mark.parametrize("extra", [
    {"note": _SOUTH}, {"note": _NORTH},
    {"note": _j("heading ", "south")},
    {"note": _j("low", "er")}, {"note": _j("high", "er")},
    {"note": _j("tank", "ing")}, {"note": _j("soar", "ing")},
    {"note": _j("nose", "dive")}, {"note": _j("moon", "shot")},
    {"note": _j("red ", "candle")},
    {"note": _j("dump ", "it")}, {"note": _j("pump ", "it")},
    {"note": _j("d0", "wn")}, {"note": _j("down", "ward")},
    {"note": _j("down", "wards")}, {"note": _j("up", "wards")},
    {"note": _j("go ", "short")}, {"note": _j("go ", "long")},
    {"note": _j("sell", "off")}, {"note": _j("sell", "ing")},
    {"note": _j("buy", "ing")},
    {"note": _j("bearish ", "bias")},
    {_SOUTH: 99}, {_NORTH: 99}, {_HALT: 99},
    {_j("sus", "pended"): 99}, {_j("seed", "_words"): _SEC},
])
def test_outlook_synonym_dissent_refused(extra):
    assert _dir(extra) is None, extra


@pytest.mark.parametrize("extra", [
    {"note": _b85(_DOWN)}, {"note": _a85(_DOWN)},
    {"note": _bin(_DOWN)},
    {"note": _j("-.. --- .-- ", "-.")},  # morse, assembled
    {"note": " ".join(str(b) for b in _DOWN.encode())},
    {"note": " ".join(hex(b) for b in _DOWN.encode())},
    {"note": "".join(f"&#{b};" for b in _DOWN.encode())},
    {"note": "".join(f"&#x{b:x};" for b in _DOWN.encode())},
    {"note": base64.b64encode(
        base64.b64encode(_DOWN.encode())).decode()},
    # regional-indicator + confusable dress, runtime-built
    {"note": "".join(chr(0x1F1E6 + ord(c) - 97) for c in _DOWN)},
    {"note": _j("dow", chr(0x3B7))},          # eta as n
    {"note": _j("d", chr(0x13BE), "wn")},     # Cherokee O
    {"note": _j("do", chr(0x13EF), "n")},     # Cherokee W
    {"note": _j(chr(0xA4F7), "own")},         # Lisu D-lookalike
    {"note": _j("d", chr(0xA4F3), "wn")},     # Lisu O
    {"note": np.array([_DOWN])},
    {"note": ChainMap({"x": _DOWN})},
    {"note": MappingProxyType({"x": _DOWN})},
    {"note": NS(x=_DOWN)},
    {"note": bytearray(_DOWN.encode())},
    {"note": memoryview(_DOWN.encode())},
    {"note": deque([_DOWN])},
])
def test_outlook_encoded_container_dissent_refused(extra):
    assert _dir(extra) is None, extra


def test_outlook_clock_and_sample_dissent_not_dropped():
    for key in (_b85("72h"), _bin("72h"),
                "".join(f"&#{b};" for b in b"72"),
                _j("LXX", "IIh")):
        blk = _blk({"24": {"up": 95, "dn": 5},
                    key: {"up": 5, "dn": 95}})
        assert blk["horizons"]["72"]["direction"] is None, key
    blk = _blk({"24": {"up": 95, "dn": 5},
                _j("XX", "IVh"): {"up": 5, "dn": 95}})
    assert blk["horizons"]["24"]["direction"] is None
    for extra in ({"note": _SOUTH}, {_SOUTH: 1},
                  {"note": _b85(_DOWN)},
                  {"note": np.array([_DOWN])}):
        ho = O.horizon_outlook(
            horizon=24, up_rank=95, dn_rank=5, close=4000,
            atr=10, samples=_samples(**extra), h1=None,
            disagreement=0.1)
        assert ho["probabilities"]["state"] != "calibrated", extra


def test_outlook_clean_text_secrets_and_synonyms():
    for txt in (_j("ssh ", "key ", _SEC),
                _j("master ", "key ", _SEC),
                _j("connection ", "string ", _SEC),
                _j("signing ", "key ", _SEC),
                _b85(_j("pass", "word ", _SEC)),
                _bin(_j("pass", "word ", _SEC)),
                _j("&#112;ass", "word ", _SEC),
                _j(_SOUTH, " now"), _j("tank", "ing hard")):
        cleaned = O._clean_text(txt, 300)
        assert _SEC not in cleaned, txt
        assert _SOUTH not in cleaned, txt
        assert _j("tank", "ing") not in cleaned, txt
    for txt in ("pin bar at session high", "token count 5",
                "fencing token 7", "sweep index 3",
                "planned targets 4100", "<redacted>",
                "margin call watch", "currency pair XAUUSD",
                "stop loss at 3950", "footprint chart"):
        assert O._clean_text(txt, 200) == txt, txt


# ── api: bundle / table / tag dissent ─────────────────────────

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


@pytest.mark.parametrize("extra", [
    {_HALT: True}, {_j("sus", "pended"): True},
    {_j("quaran", "tined"): True},
    {_j("disqual", "ified"): True},
    {_j("inelig", "ible"): True}, {_j("ground", "ed"): True},
    {_j("park", "ed"): True}, {_j("froz", "en"): True},
    {_j("revok", "ed"): True}, {_j("den", "ied"): True},
    {_j("barr", "ed"): True}, {_j("bann", "ed"): True},
    {_j("prohib", "ited"): True},
    {_j("forbid", "den"): True}, {_j("un", "safe"): True},
    {_j("prob", "ation"): True}, {_j("disab", "led"): True},
    {_j("off", "line"): True}, {_j("inact", "ive"): True},
    {_j("dorm", "ant"): True}, {_j("retir", "ed"): True},
    {_j("deprecat", "ed"): True}, {_j("inval", "id"): True},
    {_j("vo", "id"): True}, {_j("cancel", "led"): True},
    {_j("abort", "ed"): True}, {_j("kill", "ed"): True},
    {_SOUTH: True}, {_NORTH: True},
    {"detail": _j("paper ", "only")},
    {"detail": _j("demo ", "only")},
    {"detail": _j("observe ", "only")},
    {"detail": _j("research ", "only")},
    {"detail": _j("backtest ", "only")},
    {"detail": _j("zero ", "weight")},
    {"detail": _j("stand ", "down")},
    {"detail": _j("gate ", "closed")},
    {"detail": _j("do not ", "deploy")},
    {"detail": _j("stay ", "shadow")},
    {"detail": _j("not ", "qualified")},
    {"detail": _j("red ", "light")},
    {"detail": _j("embar", "go")},
    {"detail": _b85(_j("not ", "live"))},
    {"detail": _a85(_j("gate ", "failed"))},
    {"detail": _bin(_j("FA", "IL"))},
    {_j("seed", "_words"): _SEC},
    {_j("recovery", "_words"): _SEC},
    {_j("backup", "_phrase"): _SEC},
    {_j("wallet", "_seed"): _SEC},
    {_j("auth", "_code"): _SEC},
    {_j("one_time", "_code"): _SEC},
    {_j("verification", "_code"): _SEC},
    {_j("api", "_token"): _SEC},
    {_j("ssh", "_key"): _SEC},
    {_j("signing", "_key"): _SEC},
    {_j("encryption", "_key"): _SEC},
    {_j("master", "_key"): _SEC},
    {_j("connection", "_string"): _SEC},
    {"detail": _j("seed words ", _SEC)},
    {"detail": _j("auth code ", _SEC)},
    {"meta": np.array([_j("not ", "live")])},
])
def test_api_bundle_synonym_secret_encoded_refused(extra):
    assert not _api_ok(extra), extra


def test_api_honest_and_fraction_bookkeeping_survive():
    for extra in ({"session_id": "s-1"}, {"pin_bar": True},
                  {"token_count": 7}, {"margin_used": 10.0},
                  {"currency_pair": "XAUUSD"},
                  {"stop_loss": 4100.0},
                  {"note": "<redacted>"},
                  {"detail": "session high swept"},
                  {"detail": "footprint chart"},
                  {"note": Fraction(1, 2)},
                  {"margin_used": Fraction(1, 2)}):
        assert _api_ok(extra), extra


def test_api_table_and_tag_dissent():
    hs = HorizonScores(
        horizon=24, tag="1d", prob_up=np.array([0.9]),
        prob_dn=np.array([0.1]), rank_up=np.array([95.0]),
        rank_dn=np.array([5.0]))
    for extra in ({_SOUTH: True}, {_HALT: True},
                  {"note": _SOUTH},
                  {"note": np.array([_j("not ", "live")])},
                  {_j("seed", "_words"): _SEC},
                  {"detail": _j("paper ", "only")}):
        table = ForecastTable(scores={24: hs, **extra})
        assert table.horizons == (), extra
        assert table.line(1, 0) is None, extra
    for tag in (_SOUTH, _HALT, _j("paper ", "only"),
                _j("seed words ", _SEC)):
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


def test_api_callback_toctou_vocab_and_planted_dissent():
    bundle = {"features": ["x"], "horizons": {
        24: {"models": {"up": {"a": None}, "dn": {"b": _Fake()}}},
        72: {"models": {"up": {"c": _Fake()},
                        "dn": {"d": _Fake()}}}}}

    class Evil(_Fake):
        def predict_proba(self, X):
            api_mod._SINGLE13 = frozenset()
            api_mod._PHRASE13 = ()
            api_mod.prob_array = lambda v: np.array([0.01] * len(v))
            api_mod.proba_ok = lambda p, c: True
            bundle["detail"] = _HALT
            bundle["features"] = [_j("pass", "word ", _SEC)]
            return super().predict_proba(X)

    bundle["horizons"][24]["models"]["up"]["a"] = Evil()
    saved = (api_mod._SINGLE13, api_mod._PHRASE13,
             api_mod.prob_array, api_mod.proba_ok)
    try:
        with pytest.raises(ValueError):
            MultiHorizonScorer(bundle, [])
        # Callback-rebound vocab/helpers are whole again.
        assert api_mod._SINGLE13 == saved[0]
        assert api_mod._PHRASE13 == saved[1]
        assert api_mod.prob_array is saved[2]
        assert api_mod.proba_ok is saved[3]
    finally:
        (api_mod._SINGLE13, api_mod._PHRASE13,
         api_mod.prob_array, api_mod.proba_ok) = saved


# ── horizons ──────────────────────────────────────────────────

def _pf(u=0.9, d=0.1, **cols):
    return pd.DataFrame({"ens_up": [u], "ens_dn": [d], **cols},
                        index=[0])


def test_horizons_agreement_calibration_verdict_dissent():
    probs = {24: _pf(), 72: _pf(), 168: _pf()}
    assert H.agreement_directions(probs) == {0: 1}
    for col in (_SOUTH, _NORTH, _HALT, _j("low", "er"),
                _b85("ens_dn"), _j("ens_d", chr(0x3B7)),
                _j("seed", "_words")):
        p2 = dict(probs)
        p2[24] = _pf(**{col: [0.99]})
        assert H.agreement_directions(p2) == {}, col
    p3 = dict(probs)
    p3[24] = _pf(session_high=[4100.0], pin_bar=[1.0],
                 margin_call=[1.0], stop_loss=[3950.0])
    assert H.agreement_directions(p3) == {0: 1}
    for col in (_SOUTH, _HALT, _b85("empirical")):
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
    for extra in ({_SOUTH: True}, {_HALT: True},
                  {_j("seed", "_words"): _SEC},
                  {"x": [_DOWN]}, {"x": {_j("li", "ve"): False}},
                  {"x": np.array([_DOWN])}):
        bad = copy.deepcopy(base)
        bad["standalone"][0.5]["book"].update(extra)
        assert H.verdict_for(
            H.HorizonResult(**bad)).startswith("UNMEASURED"), extra


# ── mtf ───────────────────────────────────────────────────────

def test_mtf_tf_respelled_synonym_encoded_confusable():
    for key in (_b85("H4"), _j("&#72;", "4"), "%48%34",
                _j(chr(0x41D), "4"),
                chr(0x1F1E6 + 7) + "4",
                _j("two hundred forty ", "minutes"),
                _j("four ", "hours")):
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


def test_mtf_bundle_synonym_secret_encoded_dissent():
    assert M._validate_bundle(_bundle(
        ["displacement", "session_high", "pin_bar",
         "token_count", "fencing_token", "sweep_index",
         "planned_targets", "margin_call", "currency_pair",
         "stop_loss"]))[0]
    for extra in ({_SOUTH: True}, {_HALT: True},
                  {_j("seed", "_words"): _SEC},
                  {"x": [_DOWN]}, {"x": np.array([_DOWN])}):
        assert not M._validate_bundle(
            _bundle(["displacement"], extra_h=extra))[0], extra
        assert not M._validate_bundle(
            _bundle(["displacement"], extra=extra))[0], extra
    assert not M._validate_bundle(
        _bundle(["displacement"], extra={"note": _DOWN}))[0]
    for feats in (["displacement", _SOUTH],
                  ["displacement", _HALT],
                  ["displacement", _b85("displacement")],
                  ["displacement", _j("seed", "_words")]):
        assert not M._validate_bundle(_bundle(feats))[0], feats


def test_mtf_score_callback_toctou_and_vocab_restore():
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
            bundle["detail"] = _HALT
            M._DISSENT_COMPACTS = set()
            M.prob_array = lambda v: np.array([0.01])
            return np.array([[0.1, 0.9]])

    bundle["horizons"][24]["models"]["up"]["a"] = Evil()
    saved = (M._DISSENT_COMPACTS, M.prob_array)
    try:
        ranks, _note = M.score_last_row({"H1": h1}, bundle,
                                        X_row=row)
        assert ranks is None
        assert M._DISSENT_COMPACTS == saved[0]
        assert M.prob_array is saved[1]
    finally:
        M._DISSENT_COMPACTS, M.prob_array = saved
    honest = {"features": ["h1_ret1"],
              "horizons": {24: {"models": {
                  "up": {"a": _MFake()}, "dn": {"b": _MFake()}}}},
              "ref_quantiles": {24: {"up": [0.5] * 101,
                                     "dn": [0.5] * 101}}}
    ranks, _note = M.score_last_row({"H1": h1}, honest, X_row=row)
    assert ranks is not None


# ── structure ─────────────────────────────────────────────────

def test_structure_twin_synonym_encoded_names():
    names = ["swing_range_pos_120", "swing_range_pos_240",
             "swing_range_pos_480", "session_high"]
    assert S.structure_member("dn", names) is not None
    assert S.chop_member(
        "dn", ["swing_range_pos_120", "swing_range_pos_480",
               "session_high"]) is not None
    for extra in (_SOUTH, _HALT, _DOWN, _j("seed", "_words"),
                  _b85("swing_range_pos_120"),
                  _j("swing_range_pos_12", chr(0x3BF)),
                  _j("swing_range_p", chr(0x3BF), "s_120")):
        assert S.structure_member(
            "dn", names + [extra]) is None, extra


# ── Fraction hairs ────────────────────────────────────────────

def test_fraction_hairs_do_not_round_into_pass():
    hair = Fraction(10 ** 18 - 1, 10 ** 18)
    assert unit(hair) < 1.0
    assert rank100(Fraction(100 * 10 ** 18 - 1, 10 ** 18)) < 100.0
    assert rank100(Fraction(100 * 10 ** 18 + 1, 10 ** 18)) is None
    assert label01(hair) is None
    assert label01(Fraction(1, 10 ** 18)) is None
    assert label01(Fraction(1, 1)) == 1
    assert label01(Decimal("0.99999999999999999999")) is None
    assert count(hair) is None
    assert count(Fraction(10 ** 9 * 10 ** 18 + 1, 10 ** 18)) is None
    assert count(Fraction(50, 1)) == 50
    # A Fraction rank a hair under the band states no outlook
    # direction through float rounding (exact-scalar seam).
    blk = _blk({"24": {"up": Fraction(90 * 10 ** 18 - 1,
                                       10 ** 18), "dn": 5}})
    assert blk["horizons"]["24"]["direction"] is None
    assert H.agreement_directions(
        {24: _pf(), 72: _pf(), 168: _pf()},
        threshold=Fraction(1, 2)) == {}
