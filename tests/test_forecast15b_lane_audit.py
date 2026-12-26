"""Forecast round15 slice B: chunked encoded dissent
(separators . / : ; | _), NATO alfa/whisky, separated
braille, forged official_/verified_/genuine_/actual_ +
connected/healthy/ok/filled/confirmed/demo twins that
never mint live_allowed/healthy/demo/calibrated,
deque/mappingproxy/ChainMap stored dissent, callback/
descriptor tamper, and bare pass/pwd secrets with honest
pass_rate/pwd_index preserved, across calibration,
validation, walkforward, evaluate, governance and
friction.  Secrets are runtime-assembled only.  The live
gate stays blocked on dress; probabilities only where
calibrated; registry 139; thresholds unchanged."""
from __future__ import annotations

import base64
import copy
import json
from collections import ChainMap, deque
from fractions import Fraction
from types import MappingProxyType

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import calibration as C
from goldenswing.forecast import evaluate as E
from goldenswing.forecast import friction as F
from goldenswing.forecast import governance as G
from goldenswing.forecast import validation as V
from goldenswing.forecast import walkforward as W

_SEC = "hun" + "ter2" + "secret99"
_HAIR = Fraction(1, 10 ** 18)
_SEPS = [".", "/", ":", ";", "|", "_"]
_NATO = {c: w for c, w in zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"])}
_BRAILLE = {}
for _i, _c in enumerate("abcdefghij"):
    _BRAILLE[_c] = chr(0x2800 + [1, 3, 9, 25, 17, 11, 27,
                                 19, 10, 26][_i])
for _i, _c in enumerate("klmnopqrst"):
    _BRAILLE[_c] = chr(ord(_BRAILLE[chr(97 + _i)]) + 4)
for _c, _v in zip("uvwxyz", [0x25, 0x27, 0x3a, 0x2d,
                             0x3d, 0x35]):
    _BRAILLE[_c] = chr(0x2800 + _v)
_FORGED = [f"{pre}_{suf}" for pre in (
    "official", "verified", "genuine", "actual")
    for suf in ("connected", "healthy", "ok", "filled",
                "confirmed", "demo")]
_HONEST = ("session_high", "session_low", "pin_bar",
           "token_count", "fencing_token", "sweep_index",
           "planned_targets", "pass_rate", "pwd_index",
           "official_session", "actual_volume",
           "verified_range")


def _enc(word, kind):
    raw = word.encode()
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }[kind]


def _chunk(word, sep=".", kind="b64"):
    text = _enc(word, kind)
    return sep.join(text[i:i + 2]
                    for i in range(0, len(text), 2))


def _nato(word):
    return " ".join(_NATO[c] for c in word)


def _braille(word, sep=" "):
    cells = []
    for c in word:
        if c.isdigit():
            cells.append(chr(0x283c))
            cells.append(_BRAILLE["abcdefghij"[int(c) - 1]]
                         if c != "0" else _BRAILLE["j"])
        else:
            cells.append(_BRAILLE[c])
    return sep.join(cells)


def _dressed(word):
    out = [_chunk(word, sep, kind)
           for sep in _SEPS
           for kind in ("b64", "hex", "b32", "b32hex")]
    out += [_nato(word), _braille(word),
            _braille(word, "."), _braille(word, "|"),
            _braille(word, "")]
    return out


def _frame(n=100):
    idx = pd.date_range("2026-01-01", periods=n, freq="h")
    c = np.full(n, 4000.0)
    return pd.DataFrame(
        {"open": c, "high": c + 5, "low": c - 5,
         "close": c}, index=idx)


# ── calibration ───────────────────────────────────────────────

def test_magnitude_chunked_nato_braille_forged_dissent():
    for word in ("down", "fail", "blocked"):
        for dressed in _dressed(word):
            out = C.magnitude_block(
                {"24": {"up": 95, "dn": 5,
                        "note": dressed}})
            assert out["24"]["move_pressure"] is None, \
                (word, dressed)
            out = C.magnitude_block(
                {"24": {"up": 95, "dn": 5, dressed: 99}})
            assert out["24"]["move_pressure"] is None, \
                (word, dressed)
    for key in _FORGED + ["official_live_allowed",
                          "verified_calibrated",
                          "actual_healthy", "genuine_demo"]:
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, key: True}})
        assert out["24"]["move_pressure"] is None, key
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, "note": key}})
        assert out["24"]["move_pressure"] is None, key
    for key in _HONEST:
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, key: 1}})
        assert out["24"]["side"] == "up", key
    # Dressed horizon twins poison the canonical horizon.
    for twin in (_chunk("24", ".", "hex"),
                 _chunk("24", "|", "b64"),
                 _nato("24") if False else "two four",
                 _braille("24", ".")):
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5},
             twin: {"up": 5, "dn": 95}})
        assert out["24"]["move_pressure"] is None, twin
    # Containers read stored: honest folds, dissent poisons,
    # shadowed ChainMap dissent still counts.
    honest = {"24": {"up": 95, "dn": 5}}
    for wrapped in (MappingProxyType(honest),
                    ChainMap(honest), ChainMap({}, honest)):
        out = C.magnitude_block(wrapped)
        assert out["24"]["side"] == "up", wrapped
    for extra in ({"note": deque([_chunk("down")])},
                  {"note": MappingProxyType(
                      {"x": _nato("down")})},
                  {"note": ChainMap({"x": "session"},
                                    {"x": _braille("down")})},
                  {"meta": deque([{"official_demo": True}])}):
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, **extra}})
        assert out["24"]["move_pressure"] is None, extra
    out = C.magnitude_block(
        {"24": MappingProxyType({"up": 95, "dn": 5})})
    assert out["24"]["side"] == "up"
    out = C.magnitude_block(
        {"24": ChainMap({"up": 95, "dn": 5},
                        {"up": 5, "dn": 95})})
    assert out["24"]["move_pressure"] is None


def test_book_resolve_containers_and_dressed_void():
    rec = {"bar_time": "2026-01-01 00:00:00",
           "horizons": {"24": {"up": 95, "dn": 5}}}
    for resolution in (
            {"24": {"y_up": 1, "y_dn": 0,
                    "note": _chunk("down")}},
            {"24": {"y_up": 1, "y_dn": 0,
                    "official_connected": True}},
            {"24": {"y_up": 1, "y_dn": 0},
             _chunk("24", ";", "hex"): {"y_up": 0,
                                        "y_dn": 1}},
            {"24": {"y_up": 1, "y_dn": 0},
             "void": deque([_chunk("24", ".", "hex")])},
            ChainMap({"24": {"y_up": 1, "y_dn": 0}},
                     {"24": {"y_up": 0, "y_dn": 1}})):
        assert C.CalibrationBook().add(rec, resolution) == 0
    for resolution in (
            MappingProxyType(
                {"24": {"y_up": 1, "y_dn": 0}}),
            ChainMap({"24": {"y_up": 1, "y_dn": 0}}),
            {"24": {"y_up": 1, "y_dn": 0,
                    "pass_rate": 0.9, "pwd_index": 2}}):
        assert C.CalibrationBook().add(rec, resolution) == 1
    h1, atr = _frame(), np.full(100, 10.0)
    assert C.resolve_record(
        rec, h1, atr, skip=deque(["24"])) == {}
    out = C.resolve_record(
        rec, h1, atr, skip=deque([_chunk("24", ":", "hex")]))
    assert out.get("void") == [24]
    twin = {"bar_time": "2026-01-01 00:00:00",
            "horizons": {"24": {"up": 95, "dn": 5},
                         _chunk("24", "/", "b64"):
                         {"up": 5, "dn": 95}}}
    assert C.realized_outcomes(twin, h1) == {}
    assert C.resolve_record(twin, h1, atr).get("void") == [24]


def test_load_state_bare_pass_pwd_forged_chunked(tmp_path):
    sample = {"bar_time": "2026-01-01 00:00:00", "horizon": 24,
              "up": 95, "dn": 5, "ret_pct": 1.0, "run_up": 50,
              "run_dn": 10, "y_up": 1, "y_dn": 0}

    def load(obj):
        path = tmp_path / "s.json"
        path.write_text(json.dumps(obj))
        return C.load_state(path)[0]

    for extra in ({"note": "pass is " + _SEC},
                  {"note": "pwd=" + _SEC},
                  {"note": "pass " + _SEC},
                  {"pass": _SEC}, {"pwd": _SEC},
                  {"note": _chunk("password " + _SEC)},
                  {"note": _nato("down")},
                  {"official_connected": True}):
        state = load({"samples": [{**sample, **extra}]})
        assert _SEC not in json.dumps(state), extra
        assert _chunk("password " + _SEC) \
            not in json.dumps(state), extra
    state = load({"samples": [{**sample, "pass_rate": 0.9,
                               "pwd_index": 3,
                               "official_session": "london"}]})
    assert len(state["samples"]) == 1
    assert state["samples"][0]["pass_rate"] == 0.9
    assert state["samples"][0]["pwd_index"] == 3
    for gate in ({"live_allowed": False,
                  "official_live_allowed": True},
                 {"live_allowed": False,
                  "note": "pass is " + _SEC},
                 {"live_allowed": False,
                  "note": _chunk("gate passed go live")},
                 {"live_allowed": False,
                  "note": _nato("live")}):
        assert "fresh_gate" not in load({"fresh_gate": gate})
    state = load({"fresh_gate": {"live_allowed": False,
                                 "detail": "FAIL blocked"},
                  "pass_rate": 0.5, "pwd_index": 1})
    assert state["fresh_gate"]["live_allowed"] is False
    assert state["pass_rate"] == 0.5
    assert state["pwd_index"] == 1
    for key in ("pass", "pwd", "official_connected"):
        assert _SEC not in json.dumps(load({key: _SEC}))


def test_platt_descriptor_callback_tamper_and_hair():
    class DescriptorCal:
        def __init__(self):
            self.__dict__["classes_"] = np.array([0, 1])

        @property
        def classes_(self):
            return np.array([1, 0])

        def predict_proba(self, X):
            return [[0.1, 0.9]] * len(X)

    assert np.isnan(
        C.apply_platt_calibrator(DescriptorCal(), [0.5])[0])

    class CallbackCal:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            G._DISSENT_RE = G.re.compile("nomatch15")
            C.RANK_BANDS = ((0.0, 101.0, "all"),)
            self.classes_ = np.array([1, 0])
            return [[0.1, 0.9]] * len(X)

    assert np.isnan(
        C.apply_platt_calibrator(CallbackCal(), [0.5])[0])
    assert C.band_for_rank(95) == "90+"
    assert G._dissent_phrase_shaped("FAIL")
    p = np.linspace(0.05, 0.95, 100)
    y = (np.linspace(0, 1, 100) > 0.5).astype(float)
    clf = C.fit_platt_calibrator(p, y)
    out = C.apply_platt_calibrator(clf, [0.1, 0.9])
    assert 0.01 <= out[0] < out[1] <= 0.99


# ── governance ────────────────────────────────────────────────

def _gates(**kw):
    args = {
        "system": "sys",
        "oos": {"n_holdout": 100, "auc_up": 0.9,
                "auc_dn": 0.9, "horizon": 24},
        "calibration": {"n": 100, "ece": 0.01},
        "friction": {"n_signals": 100, "n_refused": 0,
                     "hit_rate": 0.9},
        "stability": {"chunks": [{"n": 34, "auc": 0.9},
                                 {"n": 33, "auc": 0.9},
                                 {"n": 33, "auc": 0.9}],
                      "pooled_auc": 0.9}}
    args.update(kw)
    return G.evaluate_gates(**args)


def test_governance_dressed_forged_bare_never_mint_live():
    assert _gates()["live_allowed"] is True
    assert G.evaluate_gates(system="sys")[
        "live_allowed"] is False
    base = {"n_holdout": 100, "auc_up": 0.9,
            "auc_dn": 0.9, "horizon": 24}
    for extra in ([{"note": d} for d in _dressed("fail")]
                  + [{k: True} for k in _FORGED]
                  + [{"note": "pass is " + _SEC},
                     {"note": "pwd " + _SEC},
                     {"pass": _SEC}, {"pwd": _SEC},
                     {"note": _chunk("password " + _SEC)}]):
        verdict = _gates(oos={**base, **extra})
        assert verdict["live_allowed"] is False, extra
        assert _SEC not in json.dumps(verdict), extra
    for extra in ({"pass_rate": 0.9}, {"pwd_index": 3},
                  {"official_session": "london"},
                  {"actual_volume": 10}):
        assert _gates(oos={**base, **extra})[
            "live_allowed"] is True, extra
    # Exact hairs at the unchanged thresholds.
    assert _gates(oos={**base, "auc_up":
                       Fraction(55, 100) - _HAIR})[
        "live_allowed"] is False
    assert _gates(calibration={
        "n": 100, "ece": Fraction(10, 100) + _HAIR})[
        "live_allowed"] is False
    assert _gates(friction={
        "n_signals": 100, "n_refused": 0,
        "hit_rate": Fraction(1, 2) + _HAIR})[
        "live_allowed"] is False


def test_governance_containers_stored_and_tamper():
    base = {"n_holdout": 100, "auc_up": 0.9,
            "auc_dn": 0.9, "horizon": 24}
    for wrapped in (MappingProxyType(base), ChainMap(base),
                    ChainMap({}, base)):
        assert _gates(oos=wrapped)["live_allowed"] is True
    for wrapped in (
            ChainMap(base, {"note": "fail"}),
            ChainMap(base, {"auc_up": 0.1}),
            ChainMap({"official_demo": True}, base),
            MappingProxyType({**base, "note": _nato("fail")})):
        assert _gates(oos=wrapped)["live_allowed"] is False
    chunks = [{"n": 34, "auc": 0.9}, {"n": 33, "auc": 0.9},
              {"n": 33, "auc": 0.9}]
    assert _gates(stability={
        "chunks": deque(chunks), "pooled_auc": 0.9})[
        "live_allowed"] is True
    bad = [MappingProxyType({**chunks[0], "note": "fail"}),
           chunks[1], chunks[2]]
    assert _gates(stability={
        "chunks": bad, "pooled_auc": 0.9})[
        "live_allowed"] is False
    verdict = _gates()
    assert G.live_use_decision(verdict) == "live"
    assert G.live_use_decision(
        MappingProxyType(verdict)) == "live"
    assert G.live_use_decision(ChainMap(
        verdict, {"live_allowed": False})) == "blocked"
    assert G.live_use_decision(
        {**verdict, "official_connected": True}) == "blocked"
    saved = G._dissent_phrase_shaped
    try:
        G._dissent_phrase_shaped = lambda value: False
        assert _gates(oos={**base, "note": "FAIL"})[
            "live_allowed"] is False
    finally:
        G._dissent_phrase_shaped = saved


# ── validation ────────────────────────────────────────────────

def _records(n=80, **kw):
    recs = []
    base = pd.Timestamp("2026-01-01")
    for i in range(n):
        bar = base + pd.Timedelta(hours=i)
        ho = {"method": "band_conditional", "direction": "UP",
              "point_price": 4040.0, "deadband_pct": 0.1,
              "interval": {"low": 3900.0, "high": 4100.0,
                           "coverage": 0.8},
              "probabilities": {
                  "state": "calibrated", "n": 100,
                  "up": 0.6, "dn": 0.2, "neutral": 0.2,
                  "large_up": 0.5, "large_dn": 0.1,
                  **kw.get("probs_extra", {})},
              "fav_excursion_usd": 40.0,
              "adv_excursion_usd": 10.0, "disagreement": 0.1,
              **kw.get("ho_extra", {})}
        if "probs_state" in kw:
            ho["probabilities"]["state"] = kw["probs_state"]
        recs.append({
            "type": "forecast", "bar_time": str(bar),
            "generated_at": str(bar), "close": 4000.0,
            "horizons": {"24": {"up": 95, "dn": 5}},
            "outlook": {"horizons": {"24": ho}},
            **kw.get("rec_extra", {})})
        recs.append({
            "type": "forecast_reconciliation",
            "bar_time": str(bar),
            "horizons": {"24": {
                "ret_pct": 1.0, "run_up": 50.0, "run_dn": 10.0,
                "y_up": 1, "y_dn": 0,
                **kw.get("out_extra", {})}}})
    return recs


def test_validation_dressed_forged_containers():
    rows, _ = V.build_scored_rows(_records())
    assert len(rows) == 80 and rows[0]["probs"] is not None
    rows, _ = V.build_scored_rows(deque(_records()))
    assert len(rows) == 80
    wrapped = [MappingProxyType(r) if i % 2 == 0
               else ChainMap(r)
               for i, r in enumerate(_records())]
    rows, _ = V.build_scored_rows(wrapped)
    assert len(rows) == 80
    shadow = [ChainMap(r, {"note": "down"})
              if r["type"] == "forecast" else r
              for r in _records()]
    rows, _ = V.build_scored_rows(shadow)
    assert rows == []
    for dressed in _dressed("down"):
        for kw in ({"ho_extra": {"note": dressed}},
                   {"rec_extra": {"note": dressed}},
                   {"out_extra": {"note": dressed}}):
            rows, _ = V.build_scored_rows(_records(**kw))
            assert rows == [], (dressed, kw)
    for key in _FORGED + ["pass", "pwd"]:
        rows, _ = V.build_scored_rows(
            _records(ho_extra={key: True}))
        assert rows == [], key
    for kw in ({"probs_extra": {"note": _chunk("down")}},
               {"probs_extra": {"official_demo": True}},
               {"probs_state": _chunk("calibrated")},
               {"probs_state": "official_calibrated"},
               {"probs_state": _nato("calibrated")}):
        rows, _ = V.build_scored_rows(_records(**kw))
        assert rows and rows[0]["probs"] is None, kw
    rows, _ = V.build_scored_rows(_records(
        ho_extra={"pass_rate": 0.9, "pwd_index": 2,
                  "official_session": "london"}))
    assert len(rows) == 80


def test_validation_battery_and_journal_dress(tmp_path):
    block = {"horizons": {"24": {"f1": None, "f2": {
        "state": "outside_band", "firm": True,
        "segment": "holdout", "n": 100, "fails": ["ece"],
        "unmeasured": []}}},
        "generated_at": "2026-01-01 00:00:00"}
    assert V.battery_block_for(block, 24) is not None
    assert V.battery_block_for(
        MappingProxyType(block), 24) is not None
    for twin in (_chunk("24", ".", "hex"), "two four",
                 _braille("24", "|")):
        noted = copy.deepcopy(block)
        noted["horizons"][twin] = noted["horizons"]["24"]
        assert V.battery_block_for(noted, 24) is None, twin
    noted = copy.deepcopy(block)
    noted["horizons"]["24"]["official_connected"] = True
    assert V.battery_block_for(noted, 24) is None
    result = {"cells": {"24|f2-trained": {
        "horizon": 24, "method": "f2-trained",
        "verdict": {"state": "within_band", "firm": True,
                    "segment": "holdout", "n": 100,
                    "fails": [], "unmeasured": [],
                    "official_healthy": True}}},
        "head_to_head": {}, "coverage": {},
        "overall": "report_ready", "journal_records": 100,
        "malformed_lines": 0}
    assert V.battery_summary(result)[
        "horizons"]["24"]["winner"] == "insufficient_data"
    path = tmp_path / "j.jsonl"
    path.write_text("\n".join([
        json.dumps({"type": "forecast", "24": 1,
                    _chunk("24", ".", "hex"): 2}),
        json.dumps({"type": "forecast",
                    "direction": "UP",
                    "note": _nato("down")}),
        json.dumps({"type": "forecast",
                    "official_connected": True}),
        json.dumps({"type": "forecast", "pass": _SEC}),
        json.dumps({"type": "forecast",
                    "bar_time": "2026-01-01",
                    "pass_rate": 0.9, "pwd_index": 1}),
    ]))
    records, malformed = V.read_journal(path)
    # Dressed duplicate/forged/pass lines are malformed;
    # a plain note line is a record the scorer refuses,
    # and honest pass_rate/pwd_index survive the read.
    assert malformed == 3
    assert len(records) == 2
    assert _SEC not in json.dumps(records)


# ── evaluate / walkforward ────────────────────────────────────

def test_evaluate_columns_attrs_index_dress():
    probs = pd.DataFrame({"ens_up": [0.9, 0.1, 0.8, 0.2],
                          "ens_dn": [0.1, 0.9, 0.2, 0.8]})
    labs = pd.DataFrame({"y_up": [1, 0, 1, 0],
                         "y_dn": [0, 1, 0, 1]})
    det = pd.Series([1.0, -1, 1, -1])
    assert len(E.auc_table(probs, labs, det)) == 4
    for col in (_dressed("down") + _FORGED
                + ["pass", "pwd", _chunk("ens_dn", "|"),
                   _chunk("future_ret", ";"),
                   _nato("bias")]):
        dressed = probs.copy()
        dressed[col] = [0.01] * 4
        assert E.auc_table(dressed, labs, det).empty, col
    for col in _HONEST:
        dressed = probs.copy()
        dressed[col] = [1.0, 2, 3, 4]
        assert not E.auc_table(dressed, labs, det).empty, col
    for attrs in ({"note": _chunk("down")},
                  {"note": deque(["down"])},
                  {"official_demo": True},
                  {"pass": _SEC}):
        dressed = probs.copy()
        dressed.attrs = attrs
        assert E.auc_table(dressed, labs, det).empty, attrs
    twin_p, twin_l = probs.copy(), labs.copy()
    twin_p.index = twin_l.index = ["one", 1, 2, 3]
    assert E.auc_table(twin_p, twin_l, det).empty


def test_walkforward_feature_attrs_mask_dress():
    rng = np.random.default_rng(0)
    n = 120
    X = pd.DataFrame({"disp": rng.normal(size=n),
                      "pass_rate": rng.normal(size=n),
                      "pwd_index": rng.normal(size=n),
                      "official_session": rng.normal(size=n)})
    y = pd.DataFrame({"y_up": (rng.random(n) > 0.5)
                      .astype(float)})
    y["y_dn"] = 1.0 - y["y_up"]
    result = W.run_walk_forward(
        X, y, 24, initial_train=60, step=60)
    assert not result.probs.empty
    for col in (_FORGED + ["pass", "pwd",
                           "deltaoscarwhiskynovember",
                           "foxtrotalfaindialima"]):
        dressed = X.copy()
        dressed[col] = rng.normal(size=n)
        with pytest.raises(ValueError):
            W.run_walk_forward(
                dressed, y, 24, initial_train=60, step=60)
    for attrs in ({"note": _chunk("future")},
                  {"official_connected": True},
                  {"note": ChainMap({"x": "fail"})}):
        dressed = X.copy()
        dressed.attrs = attrs
        with pytest.raises(ValueError):
            W.run_walk_forward(
                dressed, y, 24, initial_train=60, step=60)
    folds = W.make_folds(100, deque([True] * 100), 24,
                         initial_train=50, step=10)
    assert folds[0].test_idx[0] == 50
    with pytest.raises(ValueError):
        W.make_folds(100, ChainMap({"x": True}), 24,
                     initial_train=50, step=10)


# ── friction ──────────────────────────────────────────────────

def test_friction_name_attrs_csv_dress(tmp_path):
    times = pd.date_range("2026-01-01", periods=4, freq="h")
    spreads = pd.Series([0.2] * 4, index=times)

    def measure(series):
        return F.measure_friction(
            list(times), [0.9] * 4, [0.1] * 4,
            [1] * 4, [0] * 4, [10] * 4, series,
            threshold=0.5)

    assert measure(spreads)["n_signals"] == 4
    for name in (_dressed("fail") + _FORGED
                 + ["pass is " + _SEC]):
        dressed = spreads.copy()
        dressed.name = name
        assert measure(dressed)["n_signals"] == 0, name
    for name in ("pass_rate", "pwd_index", "session_high",
                 "official_session"):
        dressed = spreads.copy()
        dressed.name = name
        assert measure(dressed)["n_signals"] == 4, name
    for attrs in ({"note": _chunk("fail")},
                  {"note": deque([_nato("fail")])},
                  {"note": ChainMap({"x": "session"},
                                    {"x": "fail"})},
                  {"official_healthy": True},
                  {"pass": _SEC}):
        dressed = spreads.copy()
        dressed.attrs = attrs
        assert measure(dressed)["n_signals"] == 0, attrs
    dressed = spreads.copy()
    dressed.attrs = {"pass_rate": 0.9, "pwd_index": 1}
    assert measure(dressed)["n_signals"] == 4
    merged = F.merge_spread_coverage(dressed, spreads)
    assert len(merged) == 4
    bad = spreads.copy()
    bad.attrs = {"note": _braille("fail", ".")}
    assert F.merge_spread_coverage(bad, spreads).empty

    def load(extra_col, values):
        path = tmp_path / "bars.csv"
        frame = pd.DataFrame({
            "time": ["2026-01-01 00:00:00",
                     "2026-01-01 01:00:00"],
            "spread": [200, 210], extra_col: values})
        frame.to_csv(path, index=False)
        return F.load_bar_spreads(path)

    assert len(load("pass_rate", [0.9, 0.8])) == 2
    for col, values in ((_chunk("fail"), [1, 1]),
                        ("official_connected", [True, True]),
                        ("note", [_nato("fail"), "x"]),
                        ("pass", [_SEC, _SEC])):
        with pytest.raises(ValueError):
            load(col, values)


def test_composed_registry_thresholds_gate():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, name: 1}})
        assert out["24"]["side"] == "up", name
    assert G.GATES.oos_min_auc == 0.55
    assert G.GATES.cal_max_ece == 0.10
    assert V.ECE_MAX == 0.10
    assert G.evaluate_gates(system="sys")[
        "live_allowed"] is False
    rows, _ = V.build_scored_rows(
        _records(probs_state="official_calibrated"))
    assert rows[0]["probs"] is None
