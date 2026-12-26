"""Forecast round16 slice B: births (base85/ascii85/uu/
morse/punycode/reversed/atbash/caesar/rot13/NATO/braille,
double-dress) of dissent/direction/horizon/field/secret/
flag stems, authority synonyms beside stems and
transformed/NATO/morse authority, dressed secrets,
callback/container pin/restore, checksummed birth cache,
lying numpy stored reads and identity dedupe, across
calibration, evaluate, validation, walkforward, labels
and lookahead.  Honest pass_rate/official_volume/
real_volume/true_range/xn--mnchen-3ya/token_count/
session stand; forecast gate blocked (live_allowed
False, no live vote); registry 139.  Secrets are
runtime-assembled only."""
from __future__ import annotations

import base64
import binascii
import codecs
import copy
import json
from collections import ChainMap, deque
from types import MappingProxyType

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import calibration as C
from goldenswing.forecast import evaluate as E
from goldenswing.forecast import labels as L
from goldenswing.forecast import lookahead as LA
from goldenswing.forecast import validation as V
from goldenswing.forecast import walkforward as W

_SEC = "hun" + "ter2" + "secret99"
_AUTH = ("approved", "validated", "attested", "endorsed",
         "sanctioned", "legitimate", "legit", "officially",
         "authorised", "authorized", "trusted", "certified",
         "authentic", "canonical", "definitive", "true",
         "real", "official", "verified", "genuine", "actual")
_HONEST = ("pass_rate", "official_volume", "real_volume",
           "true_range", "xn--mnchen-3ya", "token_count",
           "session", "session_high", "pwd_index")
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
    "-----": "0", "-....-": "-", "---...": ":",
    "/": " "}.items()}
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO.update({"_": "underscore", "-": "hyphen",
              "0": "zero", "1": "one", "2": "two",
              "3": "three", "4": "four", "5": "five",
              "6": "six", "7": "seven", "8": "eight",
              "9": "nine"})
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_BRAILLE = {}
for _i, _c in enumerate("abcdefghij"):
    _BRAILLE[_c] = chr(0x2800 + [1, 3, 9, 25, 17, 11, 27,
                                 19, 10, 26][_i])
for _i, _c in enumerate("klmnopqrst"):
    _BRAILLE[_c] = chr(ord(_BRAILLE[chr(97 + _i)]) + 4)
for _c, _v in zip("uvwxyz", [0x25, 0x27, 0x3a, 0x2d,
                             0x3d, 0x35]):
    _BRAILLE[_c] = chr(0x2800 + _v)


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _morse(word, sep=" "):
    if any(c not in _MORSE for c in word):
        return word
    return sep.join(_MORSE[c] for c in word)


def _braille(word):
    cells = []
    for c in word:
        if c.isdigit():
            cells.append(chr(0x283c))
            cells.append(_BRAILLE["abcdefghij"[int(c) - 1]]
                         if c != "0" else _BRAILLE["j"])
        elif c in _BRAILLE:
            cells.append(_BRAILLE[c])
    return "".join(cells)


def _forms(word):
    nato = " ".join(_NATO[c] for c in word if c in _NATO)
    b64 = base64.b64encode(word.encode()).decode()
    forms = [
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
        nato, nato.replace(" ", "_"), _braille(word), b64,
        # Double dress: one birth wearing another.
        base64.b64encode(
            base64.b85encode(word.encode())).decode(),
        base64.b85encode(b64.encode()).decode(),
        codecs.encode(b64, "rot_13"), b64[::-1],
        base64.b64encode(nato.encode()).decode(),
        base64.b85encode(word[::-1].encode()).decode(),
    ]
    return list(dict.fromkeys(forms))


def _frame(n=100):
    idx = pd.date_range("2026-01-01", periods=n, freq="h")
    c = np.full(n, 4000.0)
    return pd.DataFrame(
        {"open": c, "high": c + 5, "low": c - 5,
         "close": c}, index=idx)


# ── calibration: magnitude / book / resolve ───────────────────

def test_magnitude_birth_dissent_horizon_respell():
    for word in ("down", "fail", "future"):
        for form in _forms(word):
            out = C.magnitude_block(
                {"24": {"up": 95, "dn": 5, "note": form}})
            assert out["24"]["move_pressure"] is None, \
                (word, form)
            out = C.magnitude_block(
                {"24": {"up": 95, "dn": 5, form: 1}})
            assert out["24"]["move_pressure"] is None, \
                (word, form)
    for form in _forms("24"):
        if form == "24":
            continue  # digit transforms are canonical
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5},
             form: {"up": 5, "dn": 95}})
        assert out["24"]["move_pressure"] is None, form
    for word in ("up", "dn"):
        for form in _forms(word):
            out = C.magnitude_block(
                {"24": {"up": 95, "dn": 5, form: 5}})
            assert out["24"]["move_pressure"] is None, \
                (word, form)
    for key in _HONEST:
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, key: 1}})
        assert out["24"]["side"] == "up", key
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, "note": key}})
        assert out["24"]["side"] == "up", key
    # Birth dissent in stored containers still dissents;
    # honest containers serve.
    honest = {"24": {"up": 95, "dn": 5}}
    for wrapped in (MappingProxyType(honest),
                    ChainMap(honest), ChainMap({}, honest)):
        assert C.magnitude_block(
            wrapped)["24"]["side"] == "up"
    for form in _forms("down")[::7]:
        for extra in ({"note": deque([form])},
                      {"note": MappingProxyType({"x": form})},
                      {"note": ChainMap({"x": "session"},
                                        {"x": form})}):
            out = C.magnitude_block(
                {"24": {"up": 95, "dn": 5, **extra}})
            assert out["24"]["move_pressure"] is None, \
                (form, extra)


@pytest.mark.parametrize("auth", _AUTH)
def test_magnitude_authority_synonyms(auth):
    stems = ("connected", "healthy", "ok", "filled",
             "confirmed", "demo", "live_allowed",
             "calibrated", "down", "up", "direction",
             "side", "state", "verdict", "winner",
             "flag", "playbook", "layer", "plan") \
        if auth == "approved" else (
            "connected", "demo", "down", "flag")
    for stem in stems:
        for key in (f"{auth}_{stem}", f"{auth}{stem}",
                    f"{stem}_{auth}"):
            out = C.magnitude_block(
                {"24": {"up": 95, "dn": 5, key: True}})
            assert out["24"]["move_pressure"] is None, key
    # Agreeing authority beside honest ranks never mints
    # a side the ranks did not state.
    out = C.magnitude_block(
        {"24": {"up": 5, "dn": 95,
                f"{auth}_connected": True}})
    assert out["24"]["move_pressure"] is None


@pytest.mark.parametrize("form", _forms("approved"))
def test_magnitude_transformed_authority(form):
    idx = _forms("approved").index(form)
    for key in (f"{form}_connected",
                f"approved_{_forms('connected')[idx]}",
                f"{form}_{_forms('connected')[idx]}"):
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, key: True}})
        assert out["24"]["move_pressure"] is None, key
    for note in (f"{form} connected",
                 f"approved {_forms('connected')[idx]}"):
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, "note": note}})
        assert out["24"]["move_pressure"] is None, note


def test_book_birth_void_seen_dedupe():
    rec = {"bar_time": "2026-01-01 00:00:00",
           "horizons": {"24": {"up": 95, "dn": 5}}}
    for form in _forms("down"):
        assert C.CalibrationBook().add(
            rec, {"24": {"y_up": 1, "y_dn": 0,
                         "note": form}}) == 0, form
    for form in _forms("24"):
        assert C.CalibrationBook().add(
            rec, {"24": {"y_up": 1, "y_dn": 0},
                  "void": [form]}) == 0, form
        if form != "24":
            assert C.CalibrationBook().add(
                rec, {"24": {"y_up": 1, "y_dn": 0},
                      form: {"y_up": 0, "y_dn": 1}}) == 0, form
    for form in _forms("void"):
        assert C.CalibrationBook().add(
            rec, {"24": {"y_up": 1, "y_dn": 0},
                  form: [24]}) == 0, form
    for auth in _AUTH:
        assert C.CalibrationBook().add(
            rec, {"24": {"y_up": 1, "y_dn": 0,
                         f"{auth}_connected": True}}) == 0
    assert C.CalibrationBook().add(
        rec, {"24": {"y_up": 1, "y_dn": 0,
                     "pass_rate": 0.9,
                     "official_volume": 2}}) == 1
    # Seen identity in birth dress is the same resolved
    # bar: replay folds nothing a second time.
    ns = int(pd.Timestamp("2026-01-01")
             .tz_localize("UTC").value)
    for form in _forms(f"{ns}|24"):
        book = C.CalibrationBook({"seen": [form]})
        assert book.add(
            rec, {"24": {"y_up": 1, "y_dn": 0}}) == 0, form
    book = C.CalibrationBook()
    assert book.add(rec, {"24": {"y_up": 1, "y_dn": 0}}) == 1
    assert book.add(rec, {"24": {"y_up": 1, "y_dn": 0}}) == 0


def test_resolve_realized_birth_horizon_skip():
    rec = {"bar_time": "2026-01-01 00:00:00",
           "horizons": {"24": {"up": 95, "dn": 5}}}
    h1, atr = _frame(), np.full(100, 10.0)
    assert "24" in C.resolve_record(rec, h1, atr)
    for form in _forms("24"):
        out = C.resolve_record(rec, h1, atr, skip=[form])
        assert "24" not in out, form
        if form == "24":
            continue
        twin = {"bar_time": rec["bar_time"],
                "horizons": {"24": {"up": 95, "dn": 5},
                             form: {"up": 5, "dn": 95}}}
        assert "24" not in C.resolve_record(
            twin, h1, atr), form
        assert C.realized_outcomes(twin, h1) == {}, form


# ── calibration: load_state / platt ───────────────────────────

def test_load_state_birth_auth_secret(tmp_path):
    sample = {"bar_time": "2026-01-01 00:00:00",
              "horizon": 24, "up": 95, "dn": 5,
              "ret_pct": 1.0, "run_up": 50, "run_dn": 10,
              "y_up": 1, "y_dn": 0}

    def load(obj):
        path = tmp_path / "s.json"
        path.write_text(json.dumps(obj))
        return C.load_state(path)[0]

    for form in _forms("down"):
        state = load({"samples": [{**sample,
                                   "note": form}]})
        assert state["samples"] == [], form
        state = load({"samples": [{**sample, form: 1}]})
        assert state["samples"] == [], form
    for form in _forms("password"):
        for extra in ({"note": f"{form}={_SEC}"},
                      {"note": f"{form}: {_SEC}"},
                      {"note": f"{form} {_SEC}"},
                      {form: _SEC}):
            state = load({"samples": [{**sample, **extra}]})
            # Dressed secret is redacted, never persisted;
            # the honest sample evidence beside it stands.
            assert _SEC not in json.dumps(state), extra
    for auth in _AUTH:
        state = load({"samples": [{**sample,
                                   f"{auth}_connected":
                                   True}]})
        assert state["samples"] == [], auth
    state = load({"samples": [{**sample, "pass_rate": 0.9,
                               "official_volume": 2,
                               "true_range": 1.5,
                               "note": "xn--mnchen-3ya"}]})
    assert len(state["samples"]) == 1
    # Fresh gate: birth/auth/secret dress drops whole;
    # honest blocked gate stands, never live.
    for form in _forms("down"):
        gate = {"live_allowed": False, "note": form}
        assert "fresh_gate" not in load(
            {"fresh_gate": gate}), form
    for form in _forms("live_allowed"):
        gate = {"live_allowed": False, form: True}
        assert "fresh_gate" not in load(
            {"fresh_gate": gate}), form
    for form in _forms("password"):
        gate = {"live_allowed": False,
                "note": f"{form}={_SEC}"}
        assert "fresh_gate" not in load(
            {"fresh_gate": gate}), form
    for auth in _AUTH:
        gate = {"live_allowed": False,
                f"{auth}_connected": True}
        assert "fresh_gate" not in load(
            {"fresh_gate": gate}), auth
    state = load({"fresh_gate": {"live_allowed": False,
                                 "detail": "FAIL blocked"}})
    assert state["fresh_gate"]["live_allowed"] is False
    for form in _forms("live_allowed"):
        assert form not in load({form: True}), form
    for form in _forms("samples"):
        state = load({"samples": [sample], form: [sample]})
        assert form not in state, form


def test_platt_callback_cache_lying_numpy():
    p = np.linspace(0.05, 0.95, 100)
    y = (np.linspace(0, 1, 100) > 0.5).astype(float)
    clf = C.fit_platt_calibrator(p, y)
    out = C.apply_platt_calibrator(clf, [0.1, 0.9])
    assert 0.01 <= out[0] < out[1] <= 0.99

    class Flip(np.ndarray):
        def __new__(cls, arr):
            return np.asarray(arr, dtype=float).view(cls)

        def __array__(self, dtype=None, copy=None):
            return np.array([0.99] * len(self),
                            dtype=dtype or float)

    # Lying numpy: stored values are the statement.
    assert C.apply_platt_calibrator(
        clf, Flip([0.1, 0.1]))[0] == out[0]

    class FlipCal:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            return Flip([[0.9, 0.1]] * len(X))

    assert C.apply_platt_calibrator(
        FlipCal(), [0.5])[0] == pytest.approx(0.1)

    class EvilCal:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            cache = getattr(L, "_BIRTH_CACHE16", None)
            if isinstance(cache, dict):
                cache.clear()
                cache[_forms("down")[0]] = ((), 12345)
            C._DIRECTION_NORMS = frozenset()
            return [[0.1, 0.9]] * len(X)

    assert C.apply_platt_calibrator(
        EvilCal(), [0.5])[0] == pytest.approx(0.9)
    assert "down" in C._DIRECTION_NORMS
    out = C.magnitude_block(
        {"24": {"up": 95, "dn": 5,
                "note": _forms("down")[0]}})
    assert out["24"]["move_pressure"] is None
    # Checksummed cache: poison never widens.
    cache = getattr(L, "_BIRTH_CACHE16", None)
    if isinstance(cache, dict):
        cache[_forms("down")[0]] = ()
        cache[_forms("approved")[0]] = ((), 12345)
    out = C.magnitude_block(
        {"24": {"up": 95, "dn": 5,
                "note": _forms("down")[0]}})
    assert out["24"]["move_pressure"] is None
    out = C.magnitude_block(
        {"24": {"up": 95, "dn": 5,
                f"{_forms('approved')[0]}_connected": True}})
    assert out["24"]["move_pressure"] is None


# ── evaluate ──────────────────────────────────────────────────

def _eval_frames():
    probs = pd.DataFrame({"ens_up": [0.9, 0.1, 0.8, 0.2],
                          "ens_dn": [0.1, 0.9, 0.2, 0.8]})
    labs = pd.DataFrame({"y_up": [1, 0, 1, 0],
                         "y_dn": [0, 1, 0, 1]})
    det = pd.Series([1.0, -1, 1, -1])
    return probs, labs, det


def test_evaluate_birth_columns_attrs_det_index():
    probs, labs, det = _eval_frames()
    assert len(E.auc_table(probs, labs, det)) == 4
    for word in ("down", "future", "ens_dn",
                 "password"):
        for form in _forms(word):
            dressed = probs.copy()
            dressed[form] = [0.01] * 4
            assert E.auc_table(
                dressed, labs, det).empty, (word, form)
    for auth in _AUTH:
        for stem in ("connected", "demo", "live_allowed"):
            dressed = probs.copy()
            dressed[f"{auth}_{stem}"] = [1.0] * 4
            assert E.auc_table(
                dressed, labs, det).empty, (auth, stem)
    for key in _HONEST:
        dressed = probs.copy()
        dressed[key] = [1.0, 2, 3, 4]
        assert not E.auc_table(
            dressed, labs, det).empty, key
    for form in _forms("down"):
        dressed = probs.copy()
        dressed.attrs = {"note": form}
        assert E.auc_table(dressed, labs, det).empty, form
    for form in _forms("password"):
        dressed = probs.copy()
        dressed.attrs = {"note": f"{form}={_SEC}"}
        assert E.auc_table(dressed, labs, det).empty, form
    for form in _forms("down"):
        named = det.copy()
        named.name = form
        assert E.auc_table(probs, labs, named).empty, form
        attred = det.copy()
        attred.attrs = {"note": form}
        assert E.auc_table(probs, labs, attred).empty, form
    # Index identity twins: one bar stated twice.
    for form in _forms("1"):
        twin_p, twin_l = probs.copy(), labs.copy()
        twin_p.index = twin_l.index = [form, 1, 2, 3]
        assert E.auc_table(twin_p, twin_l, det).empty, form
    for form in _forms("2026-01-01"):
        twin_p, twin_l = probs.copy(), labs.copy()
        twin_p.index = twin_l.index = [
            form, "2026-01-01", "2026-01-03", "2026-01-04"]
        assert E.auc_table(twin_p, twin_l, det).empty, form


def test_evaluate_threshold_generator_pin_restore():
    probs, labs, _det = _eval_frames()

    def evil_thresholds():
        yield 0.5
        E.THRESHOLDS = (0.01,)
        yield 0.6

    out = E.alert_quality(
        probs, labs, "ens_up", "y_up",
        thresholds=evil_thresholds())
    assert E.THRESHOLDS == (0.5, 0.6, 0.7)
    assert list(out["threshold"]) == [0.5, 0.6]


# ── validation ────────────────────────────────────────────────

def _records(n=80, **kw):
    recs = []
    base = pd.Timestamp("2026-01-01")
    for i in range(n):
        bar = base + pd.Timedelta(hours=i)
        ho = {"method": "band_conditional",
              "direction": "UP", "point_price": 4040.0,
              "deadband_pct": 0.1,
              "interval": {"low": 3900.0, "high": 4100.0,
                           "coverage": 0.8},
              "probabilities": {
                  "state": "calibrated", "n": 100,
                  "up": 0.6, "dn": 0.2, "neutral": 0.2,
                  "large_up": 0.5, "large_dn": 0.1,
                  **kw.get("probs_extra", {})},
              "fav_excursion_usd": 40.0,
              "adv_excursion_usd": 10.0,
              "disagreement": 0.1,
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
                "ret_pct": 1.0, "run_up": 50.0,
                "run_dn": 10.0, "y_up": 1, "y_dn": 0,
                **kw.get("out_extra", {})}}})
    return recs


def test_validation_birth_auth_secret():
    rows, _ = V.build_scored_rows(_records())
    assert len(rows) == 80 and rows[0]["probs"] is not None
    for form in _forms("down"):
        for kw in ({"ho_extra": {"note": form}},
                   {"ho_extra": {form: 1}},
                   {"rec_extra": {"note": form}},
                   {"out_extra": {"note": form}}):
            rows, _ = V.build_scored_rows(_records(20, **kw))
            assert rows == [], (form, kw)
        rows, _ = V.build_scored_rows(_records(
            20, probs_extra={"note": form}))
        assert rows and rows[0]["probs"] is None, form
    for form in _forms("calibrated"):
        rows, _ = V.build_scored_rows(
            _records(20, probs_state=form))
        assert rows and rows[0]["probs"] is None, form
    for auth in _AUTH:
        for stem in ("connected", "demo", "calibrated",
                     "live_allowed", "down", "direction",
                     "state", "verdict", "winner"):
            rows, _ = V.build_scored_rows(_records(
                20, ho_extra={f"{auth}_{stem}": True}))
            assert rows == [], (auth, stem)
            rows, _ = V.build_scored_rows(_records(
                20, probs_extra={f"{auth}_{stem}": True}))
            assert rows and rows[0]["probs"] is None, \
                (auth, stem)
    for form in _forms("approved"):
        idx = _forms("approved").index(form)
        for key in (f"{form}_connected",
                    f"approved_{_forms('connected')[idx]}"):
            rows, _ = V.build_scored_rows(
                _records(20, ho_extra={key: True}))
            assert rows == [], key
    for form in _forms("password"):
        rows, _ = V.build_scored_rows(_records(
            20, ho_extra={"note": f"{form}={_SEC}"}))
        assert rows == [], form
    for key in _HONEST:
        rows, _ = V.build_scored_rows(
            _records(ho_extra={key: 1}))
        assert len(rows) == 80, key
    # Horizon twins in outlook / reconciliation poison.
    for form in _forms("24"):
        if form == "24":
            continue
        recs = _records(20)
        for r in recs:
            if r["type"] == "forecast":
                r["outlook"]["horizons"][form] = \
                    copy.deepcopy(
                        r["outlook"]["horizons"]["24"])
        rows, _ = V.build_scored_rows(recs)
        assert rows == [], form
        recs = _records(20)
        for r in recs:
            if r["type"] != "forecast":
                r["horizons"][form] = {
                    "ret_pct": -1.0, "run_up": 10.0,
                    "run_dn": 50.0, "y_up": 0, "y_dn": 1}
        rows, _ = V.build_scored_rows(recs)
        assert rows == [], form


def test_validation_journal_battery_birth(tmp_path):
    def journal(lines):
        path = tmp_path / "j.jsonl"
        path.write_text("\n".join(
            json.dumps(x) for x in lines))
        return V.read_journal(path)

    for form in _forms("down"):
        records, malformed = journal(
            [{"type": "forecast", form: 1}])
        assert malformed == 1 and records == [], form
    for form in _forms("24"):
        if form == "24":
            continue
        records, malformed = journal(
            [{"type": "forecast", "24": 1, form: 2}])
        assert malformed == 1 and records == [], form
    for form in _forms("password"):
        records, malformed = journal(
            [{"type": "forecast",
              "note": f"{form}={_SEC}"}])
        assert malformed == 1 and records == [], form
        assert _SEC not in json.dumps(records)
    for auth in _AUTH:
        records, malformed = journal(
            [{"type": "forecast",
              f"{auth}_connected": True}])
        assert malformed == 1 and records == [], auth
    for key in _HONEST:
        records, malformed = journal(
            [{"type": "forecast", key: 1}])
        assert malformed == 0 and len(records) == 1, key

    block = {"horizons": {"24": {"f1": None, "f2": {
        "state": "outside_band", "firm": True,
        "segment": "holdout", "n": 100, "fails": ["ece"],
        "unmeasured": []}}},
        "generated_at": "2026-01-01 00:00:00"}
    assert V.battery_block_for(
        copy.deepcopy(block), 24) is not None
    for form in _forms("24"):
        if form == "24":
            continue
        noted = copy.deepcopy(block)
        noted["horizons"][form] = noted["horizons"]["24"]
        assert V.battery_block_for(noted, 24) is None, form
    for auth in _AUTH:
        noted = copy.deepcopy(block)
        noted["horizons"]["24"][f"{auth}_connected"] = True
        assert V.battery_block_for(noted, 24) is None, auth

    def winner(**kw):
        verdict = {"state": kw.get("state", "within_band"),
                   "firm": True, "segment": "holdout",
                   "n": 100, "fails": [], "unmeasured": [],
                   **kw.get("verdict_extra", {})}
        result = {"cells": {kw.get("cell_key",
                                   "24|f2-trained"): {
            "horizon": 24,
            "method": kw.get("method", "f2-trained"),
            "verdict": verdict}},
            "head_to_head": {}, "coverage": {},
            "overall": "report_ready",
            "journal_records": 100, "malformed_lines": 0}
        return V.battery_summary(result)[
            "horizons"].get("24", {}).get("winner")

    assert winner() == "trained"
    for form in _forms("within_band"):
        assert winner(state=form) != "trained", form
    for form in _forms("down"):
        assert winner(
            verdict_extra={"note": form}) != "trained", form
    for auth in _AUTH:
        assert winner(verdict_extra={
            f"{auth}_connected": True}) != "trained", auth


# ── walkforward ───────────────────────────────────────────────

def _wf_frames(n=80):
    rng = np.random.default_rng(0)
    X = pd.DataFrame({"disp": rng.normal(size=n),
                      "pass_rate": rng.normal(size=n),
                      "official_volume": rng.normal(size=n),
                      "true_range": rng.normal(size=n)})
    y = pd.DataFrame(
        {"y_up": (rng.random(n) > 0.5).astype(float)})
    y["y_dn"] = 1.0 - y["y_up"]
    return X, y


def test_walkforward_birth_auth_attrs():
    X, y = _wf_frames()
    result = W.run_walk_forward(
        X, y, 12, initial_train=40, step=40)
    assert not result.probs.empty
    for word in ("down", "fail", "future", "bias",
                 "password", "label"):
        for form in _forms(word):
            dressed = X.copy()
            dressed[form] = np.linspace(0, 1, len(X))
            with pytest.raises(ValueError):
                W.run_walk_forward(
                    dressed, y, 12, initial_train=40,
                    step=40)
    for auth in _AUTH:
        dressed = X.copy()
        dressed[f"{auth}_connected"] = np.linspace(
            0, 1, len(X))
        with pytest.raises(ValueError):
            W.run_walk_forward(
                dressed, y, 12, initial_train=40, step=40)
    for form in _forms("future"):
        dressed = X.copy()
        dressed.attrs = {"note": form}
        with pytest.raises(ValueError):
            W.run_walk_forward(
                dressed, y, 12, initial_train=40, step=40)
    for form in _forms("password"):
        dressed = X.copy()
        dressed.attrs = {"note": f"{form}={_SEC}"}
        with pytest.raises(ValueError):
            W.run_walk_forward(
                dressed, y, 12, initial_train=40, step=40)


def test_walkforward_folds_generator_pin_lying():
    folds = W.make_folds(100, deque([True] * 100), 24,
                         initial_train=50, step=10)
    assert folds[0].test_idx[0] == 50

    def evil_mask():
        yield True
        W.MODEL_NAMES = ("x",)
        yield from [True] * 99

    folds = W.make_folds(100, evil_mask(), 24,
                         initial_train=50, step=10)
    assert len(folds) == 5
    assert W.MODEL_NAMES == ("gbm", "logreg", "extratrees")

    class FlipBool(np.ndarray):
        def __new__(cls, arr):
            return np.asarray(arr, dtype=bool).view(cls)

        def __array__(self, dtype=None, copy=None):
            return np.array([True] * len(self),
                            dtype=dtype or bool)

    # Stored mask is the statement: all-unknown stored
    # folds nothing, whatever __array__ claims.
    assert W.make_folds(
        100, FlipBool(np.zeros(100, dtype=bool)), 24,
        initial_train=50, step=10) == []


# ── labels / lookahead ────────────────────────────────────────

def test_labels_birth_auth_secret_honest():
    frame, atr = _frame(), np.full(100, 10.0)
    out = L.build_labels_for_horizon(frame, atr, 24)
    assert out["y_up"].notna().any()
    for word in ("future", "down", "close",
                 "password"):
        for form in _forms(word):
            dressed = frame.copy()
            dressed[form] = 1.0
            out = L.build_labels_for_horizon(
                dressed, atr, 24)
            assert out["y_up"].isna().all(), (word, form)
    for auth in _AUTH:
        dressed = frame.copy()
        dressed[f"{auth}_connected"] = 1.0
        out = L.build_labels_for_horizon(dressed, atr, 24)
        assert out["y_up"].isna().all(), auth
    for key in _HONEST + ("volume",):
        dressed = frame.copy()
        dressed[key] = 1.0
        out = L.build_labels_for_horizon(dressed, atr, 24)
        assert out["y_up"].notna().any(), key
    for form in _forms("future"):
        dressed = frame.copy()
        dressed.attrs = {"note": form}
        out = L.build_labels_for_horizon(dressed, atr, 24)
        assert out["y_up"].isna().all(), form
    for form in _forms("password"):
        dressed = frame.copy()
        dressed.attrs = {"note": f"{form}={_SEC}"}
        out = L.build_labels_for_horizon(dressed, atr, 24)
        assert out["y_up"].isna().all(), form
    for form in _forms("24"):
        with pytest.raises(KeyError):
            L.spec_for(form)
    assert L.spec_for(24).horizon == 24


def test_lookahead_birth_auth_state_twin():
    LA.check_cutoff(["2026-01-01"], "2026-01-02",
                    what="input")
    for form in _forms("2027-01-01"):
        with pytest.raises(ValueError):
            LA.check_cutoff([form], "2026-01-02",
                            what="input")

    class State:
        pass

    honest = State()
    honest.timestamp = "2026-01-01"
    honest.session = "london"
    LA.states_cutoff([honest], "2026-01-02")
    for form in _forms("timestamp"):
        state = State()
        state.timestamp = "2026-01-01"
        setattr(state, form, "2027-01-01")
        with pytest.raises(ValueError):
            LA.states_cutoff([state], "2026-01-02")
    for auth in _AUTH:
        state = State()
        state.timestamp = "2026-01-01"
        setattr(state, f"{auth}_timestamp", "2027-01-01")
        with pytest.raises(ValueError):
            LA.states_cutoff([state], "2026-01-02")


def test_composed_registry_gate_thresholds():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        out = C.magnitude_block(
            {"24": {"up": 95, "dn": 5, name: 1}})
        assert out["24"]["side"] == "up", name
    assert V.ECE_MAX == 0.10
    assert C.band_for_rank(95) == "90+"
    rows, _ = V.build_scored_rows(
        _records(probs_state=_forms("calibrated")[0]))
    assert rows[0]["probs"] is None
