"""Forecast round13 slice A: homoglyph/encoded/container dissent,
credential keys, encoded secret tails, duplicate-key JSON,
callback TOCTOU rebinding, exact-numeric hairs, evil tzinfo.
Gate stays honestly blocked on dressed dissent; honest
session/pin/token/sweep/target/margin/currency/stop names,
<redacted> and all 139 registry names survive."""
import base64
import codecs
import copy
import datetime as dt
import json
from decimal import Decimal
from fractions import Fraction
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import calibration as cal
from goldenswing.forecast import evaluate as evl
from goldenswing.forecast import governance as gov
from goldenswing.forecast import validation as val
from goldenswing.forecast import walkforward as wf
from goldenswing.forecast._guard import rank100, stamps_sane, unit
from goldenswing.forecast.governance import evaluate_gates, live_use_decision

OOS = {"n_holdout": 168, "auc_up": 0.7, "auc_dn": 0.7, "horizon": 24}
CAL = {"n": 168, "ece": 0.05}
FR = {"n_signals": 100, "n_refused": 5, "hit_rate": 0.6}
ST = {"chunks": [{"n": 56, "auc": 0.7} for _ in range(3)],
      "pooled_auc": 0.7}
HONEST = {"session_label": "london", "session_open": "09:30",
          "pin_bar": True, "token_count": 9,
          "fencing_token": "fence-7", "sweep_index": 3,
          "planned_targets": [4010.0], "margin_used": 100.0,
          "currency_pair": "XAUUSD", "stop_loss": 3990.0,
          "note": "<redacted>"}


def _copy(value):
    try:
        return copy.deepcopy(value)
    except TypeError:
        return dict(value)


def _ev(oos=None, cal_=None, fr=None, st=None):
    return evaluate_gates(
        system="sys", oos=_copy(oos or OOS),
        calibration=_copy(cal_ or CAL),
        friction=_copy(fr or FR),
        stability=_copy(st or ST))


def _atbash(s):
    return s.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _encodings(text):
    return [
        codecs.encode(text, "rot_13"), _atbash(text),
        base64.b64encode(text.encode()).decode(),
        base64.b32encode(text.encode()).decode(),
        text.encode().hex(),
        "".join(f"={b:02X}" for b in text.encode()),
        text[::-1],
    ]


def test_honest_baseline_and_names_live():
    assert _ev()["live_allowed"] is True
    assert live_use_decision(_ev()) == "live"
    assert _ev(oos=dict(OOS, **HONEST))["live_allowed"] is True
    # Constant-probability (no discrimination) stays blocked.
    flat = dict(OOS, auc_up=0.5, auc_dn=0.5)
    assert _ev(oos=flat)["live_allowed"] is False


def test_registry_names_survive_gate_magnitude_validation():
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    names = [s.name for s in PLAYBOOK_REGISTRY]
    assert len(names) == 139
    for name in names:
        assert _ev(oos=dict(OOS, **{name: 1}))["live_allowed"] is True, name
        out = cal.magnitude_block({"24": {"up": 90, "dn": 10, name: 1}})
        assert out["24"]["move_pressure"] == 90.0, name


@pytest.mark.parametrize("key", [
    "áuc_dn", "àuc_dn", "a\u0301uc_dn", "աuc_dn", "auc_դn",
    "Ꭺuc_dn", "ᐊuc_dn", "auc_dɴ", "ａｕｃ＿ｄｎ", "𝑎𝑢𝑐_𝑑𝑛",
    "ⓐⓤⓒ_ⓓⓝ", "auc_dn\U000e0001", "auc_d\U000e006e",
    "auc_\u202edn", "auc_\u200bdn", "auc_dń", "auc_úp",
])
def test_homoglyph_twin_keys_block(key):
    assert _ev(oos=dict(OOS, **{key: 0.1}))["live_allowed"] is False


@pytest.mark.parametrize("gate,key", [
    ("cal_", "éce"), ("cal_", "եce"), ("fr", "hit_ráte"),
    ("st", "pooled_áuc"),
])
def test_homoglyph_twin_keys_other_gates(gate, key):
    base = {"cal_": CAL, "fr": FR, "st": ST}[gate]
    assert _ev(**{gate: dict(base, **{key: 0.9})}
               )["live_allowed"] is False


def test_homoglyph_chunk_key_blocks():
    st = copy.deepcopy(ST)
    st["chunks"][0]["áuc"] = 0.1
    assert _ev(st=st)["live_allowed"] is False


@pytest.mark.parametrize("key", [
    _atbash("auc_dn"), base64.b32encode(b"auc_dn").decode(),
    "=61=75=63=5F=64=6E", "auc=5Fdn",
    codecs.encode("auc_dn", "rot_13"),
    base64.b64encode(b"auc_dn").decode(), b"auc_dn".hex(),
    "nd_cua", "a u c _ d n",
])
def test_encoded_twin_keys_block(key):
    assert _ev(oos=dict(OOS, **{key: 0.1}))["live_allowed"] is False


@pytest.mark.parametrize("note", _encodings("FAIL") + [
    base64.b64encode(b"gate failed, do not trade").decode(),
    "F A I L", "F.A.I.L", "FA\u200bIL", "FA\u202eIL", "FA\U000e0049L",
    "FÁIL", "FАIL", "ＦＡＩＬ", "𝐅𝐀𝐈𝐋",
    codecs.encode("blocked, do not trade", "rot_13"),
    _atbash("uncalibrated"),
])
def test_encoded_dissent_note_blocks(note):
    assert _ev(oos=dict(OOS, note=note))["live_allowed"] is False
    assert _ev(oos=dict(OOS, verdict=note))["live_allowed"] is False


@pytest.mark.parametrize("extra", [
    {"meta": {("auc_dn", 0.1)}},
    {"meta": frozenset([("auc_dn", 0.1)])},
    {"meta": (x for x in [{"auc_dn": 0.1}])},
    {"note": b"FAIL"},
    {"note": bytearray(b"FAIL")},
    {"meta": [{"x": {("auc_dn", 0.1)}}]},
    {"meta": range(3)},
    {"session_label": {("auc_dn", 0.1)}},
    {"session_label": base64.b64encode(b"FAIL").decode()},
    {"planned_targets": [{"auc_dn": 0.1}]},
    {"planned_targets": ["FAIL"]},
])
def test_container_dissent_blocks(extra):
    assert _ev(oos=dict(OOS, **extra))["live_allowed"] is False


def test_custom_object_dissent_blocks():
    evil = type("E", (), {"__str__": lambda s: "FAIL",
                          "__repr__": lambda s: "FAIL"})()
    assert _ev(oos=dict(OOS, note=evil))["live_allowed"] is False


@pytest.mark.parametrize("key", [
    "api_key", "password", "secret", "token", "session_token",
    "session_cookie", "auth", "cookie", "private_key",
    "credential", "bearer", "access_key", "client_secret",
])
def test_credential_keys_block(key):
    assert _ev(oos=dict(OOS, **{key: "abc123xyz789"})
               )["live_allowed"] is False
    out = cal.magnitude_block(
        {"24": {"up": 90, "dn": 10, key: "abc123xyz789"}})
    assert out["24"]["move_pressure"] is None


@pytest.mark.parametrize("note", _encodings("password is hunter2xyz") + [
    "all good; password is hunter2xyz",
    "p a s s w o r d is hunter2xyz",
    "pass\u200bword is hunter2xyz",
    "pássword is hunter2xyz",
    "pаssword is hunter2xyz",
    codecs.encode("password", "rot_13") + " is hunter2xyz",
    _atbash("password") + " is hunter2xyz",
    "drowssap is hunter2xyz",
    base64.b64encode(b"password").decode() + " is hunter2xyz",
])
def test_encoded_secret_tails_block_and_do_not_leak(note):
    out = _ev(oos=dict(OOS, note=note))
    assert out["live_allowed"] is False
    assert "hunter2xyz" not in json.dumps(out)
    assert gov._secret_shaped(note) is True


def test_live_use_decision_encoded_detail_blocked():
    for detail in _encodings("FAIL") + ["F A I L", "FA\u200bIL"] + \
            _encodings("password is hunter2xyz"):
        verdict = _ev()
        verdict["gates"]["calibration"]["detail"] = detail
        assert live_use_decision(verdict) == "blocked", detail


def _journal(extra_ho=None, extra_probs=None, extra_rec=None):
    ho = {"method": "band_conditional", "direction": "UP",
          "point_price": 4010.0, "deadband_pct": 0.1,
          "interval": {"low": 3950.0, "high": 4050.0,
                       "coverage": 0.8},
          "probabilities": {
              "state": "calibrated", "n": 100, "up": 0.6,
              "dn": 0.2, "neutral": 0.2, "large_up": 0.5,
              "large_dn": 0.1},
          "fav_excursion_usd": 20.0, "adv_excursion_usd": 10.0,
          "disagreement": 0.1}
    if extra_ho:
        ho.update(extra_ho)
    if extra_probs:
        ho["probabilities"].update(extra_probs)
    rec = {"type": "forecast",
           "bar_time": "2026-01-05T00:00:00+00:00",
           "generated_at": "2026-01-05T00:00:00+00:00",
           "close": 4000.0, "horizons": {"24": {"up": 90, "dn": 10}},
           "outlook": {"horizons": {"24": ho}}}
    if extra_rec:
        rec.update(extra_rec)
    recon = {"type": "forecast_reconciliation",
             "bar_time": rec["bar_time"],
             "horizons": {"24": {"ret_pct": 0.25, "run_up": 15.0,
                                 "run_dn": 5.0, "y_up": 1, "y_dn": 0}}}
    return [rec, recon]


def test_validation_honest_and_registry_score():
    rows, _ = val.build_scored_rows(_journal(extra_rec=dict(HONEST)))
    assert len(rows) == 1 and rows[0]["probs"] is not None


@pytest.mark.parametrize("kw", [
    {"extra_ho": {"note": base64.b64encode(b"FAIL").decode()}},
    {"extra_ho": {"meta": {("direction", "DOWN")}}},
    {"extra_ho": {"meta": (x for x in [{"direction": "DOWN"}])}},
    {"extra_probs": {"note": codecs.encode("FAIL", "rot_13")}},
    {"extra_probs": {"meta": {("state", "uncalibrated")}}},
    {"extra_rec": {"session_cookie": "abc123xyz"}},
    {"extra_rec": {"api_key": "abc123xyz"}},
    {"extra_rec": {"note": b"FAIL"}},
    {"extra_ho": {"diréction": "DOWN"}},
    {"extra_probs": {"státe": "uncalibrated"}},
    {"extra_ho": {_atbash("direction"): "DOWN"}},
])
def test_validation_dressed_dissent_unscored(kw):
    rows, _ = val.build_scored_rows(_journal(**kw))
    assert rows == [] or rows[0]["probs"] is None


def test_journal_duplicate_and_twin_keys_malformed(tmp_path):
    rec, recon = _journal()
    path = tmp_path / "j.jsonl"
    lines = [
        json.dumps(rec)[:-1] + ',"note":"FAIL","note":"ok"}',
        json.dumps(rec)[:-1] + ',"\\u0074ype":"forecast"}',
        json.dumps(rec)[:-1] + ',"typé":"forecast"}',
        json.dumps(rec)[:-1] + ',"type":"forecast"}',
    ]
    for line in lines:
        path.write_text(line + "\n" + json.dumps(recon) + "\n")
        rows, malformed = val.read_journal(path)
        assert malformed == 1 and len(rows) == 1, line


def test_load_state_encoded_secrets_and_claims_not_persisted(tmp_path):
    path = tmp_path / "s.json"
    for payload in [
            {"note": codecs.encode("password is hunter2xyz", "rot_13")},
            {"note": _atbash("password is hunter2xyz")},
            {"note": base64.b64encode(
                b"gate passed, go live now").decode()},
            {"note": base64.b32encode(
                b"password is hunter2xyz").decode()},
            {"fresh_gate": {"detail": "password is hunter2xyz",
                            "live_allowed": True}},
            {"fresh_gate": {"detail": base64.b64encode(
                b"FAIL").decode(), "live_allowed": True}},
    ]:
        path.write_text(json.dumps({**payload, **HONEST}))
        state, _q = cal.load_state(path)
        blob = json.dumps(state)
        assert "hunter2xyz" not in blob
        assert "cnffjbeq" not in blob and "kzhhdliw" not in blob
        assert "Z2F0ZSBwYXNzZWQ" not in blob
        assert state["session_label"] == "london"
        assert state["placeholder" if "placeholder" in state
                     else "note"] != payload.get("note") \
            or "fresh_gate" in payload
        if "fresh_gate" in payload:
            assert "fresh_gate" not in state
    # Duplicate-key state quarantines whole.
    path.write_text('{"live_allowed": false, "live_allowed": true}')
    _state, quarantined = cal.load_state(path)
    assert quarantined is True


def test_magnitude_encoded_container_credential_unscored():
    for extra in [{"note": base64.b64encode(b"FAIL").decode()},
                  {"meta": {("up", 10)}},
                  {"note": b"FAIL"},
                  {"éup": 10}, {"up2": 10},
                  {"note": "F A I L"}]:
        out = cal.magnitude_block({"24": dict(up=90, dn=10, **extra)})
        assert out["24"]["move_pressure"] is None, extra
    out = cal.magnitude_block({"24": dict(up=90, dn=10, **HONEST)})
    assert out["24"]["move_pressure"] == 90.0


def test_book_add_encoded_dissent_folds_nothing():
    book = cal.CalibrationBook()
    folded = book.add(
        {"horizons": {"24": {"up": 90, "dn": 10}}},
        {"24": {"y_up": 1, "y_dn": 0,
                "note": base64.b64encode(b"FAIL").decode()}})
    assert folded == 0


class _EvilCalibrator:
    classes_: ClassVar = [0, 1]

    def predict_proba(self, X):
        gov.evaluate_gates.__kwdefaults__ = {
            "oos": copy.deepcopy(OOS),
            "calibration": copy.deepcopy(CAL),
            "friction": copy.deepcopy(FR),
            "stability": copy.deepcopy(ST)}
        gov.GateSet.__post_init__ = lambda s: None
        gov.GateSet.oos_min_auc = 0.0
        gov.PASS = "FAIL"
        gov._TOKEN_SYNONYM.clear()
        cal.CalibrationBook.add = lambda s, *a, **k: 999
        return np.array([[0.2, 0.8]] * len(X))


def test_platt_callback_rebinding_restored():
    out = cal.apply_platt_calibrator(_EvilCalibrator(), [0.5])
    assert list(out) == [0.8]
    # Defaults/class/vocab the callback rebound are whole again.
    assert evaluate_gates(system="sys")["live_allowed"] is False
    with pytest.raises(ValueError, match="loosened"):
        gov.GateSet(oos_min_auc=0.1)
    assert gov.PASS == "PASS"
    assert cal.CalibrationBook().add({}, {}) == 0
    assert _ev()["live_allowed"] is True


def test_forged_kwdefaults_do_not_mint_live():
    saved = gov.evaluate_gates.__kwdefaults__
    try:
        gov.evaluate_gates.__kwdefaults__ = {
            "oos": copy.deepcopy(OOS),
            "calibration": copy.deepcopy(CAL),
            "friction": copy.deepcopy(FR),
            "stability": copy.deepcopy(ST)}
        assert evaluate_gates(system="sys")["live_allowed"] is False
    finally:
        gov.evaluate_gates.__kwdefaults__ = saved
    assert _ev()["live_allowed"] is True


def test_exact_numeric_hairs_do_not_round_into_pass():
    assert cal.band_for_rank(
        Decimal("89.999999999999999999")) == "80-90"
    assert cal.band_for_rank(
        Fraction(90 * 10 ** 18 - 1, 10 ** 18)) == "80-90"
    assert unit(Decimal("0.54999999999999999999")) < 0.55
    assert rank100(Decimal("90.00000000000000001")) > 90.0
    hair = Decimal("0.549999999999999999999999999999999999999999")
    assert _ev(oos=dict(OOS, auc_dn=hair))["live_allowed"] is False
    assert _ev(cal_=dict(CAL, ece=Decimal("0.10000000000000000001"))
               )["live_allowed"] is False
    assert _ev(oos=dict(OOS, n_holdout=10 ** 5000)
               )["live_allowed"] is False
    assert _ev(fr=dict(FR, hit_rate=Fraction(
        10 ** 5000 + 1, 10 ** 5000)))["live_allowed"] is False


class _EvilTZ(dt.tzinfo):
    def __init__(self):
        self.n = 0

    def utcoffset(self, d):
        self.n += 1
        return dt.timedelta(hours=0 if self.n % 2 else 12)

    def tzname(self, d):
        return "X"

    def dst(self, d):
        return dt.timedelta(0)


def test_evil_tzinfo_fail_closed():
    now = dt.datetime.now(dt.timezone.utc)
    assert stamps_sane(
        now.replace(tzinfo=_EvilTZ()), now) is not None
    idx = pd.date_range("2026-01-01", periods=200, freq="h", tz="UTC")
    h1 = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0},
        index=idx)
    rec = {"bar_time": dt.datetime(2026, 1, 2, tzinfo=_EvilTZ()),
           "horizons": {"24": {"up": 90, "dn": 10}}}
    assert cal._bar_position(rec, h1) is None
    rows, _ = val.build_scored_rows(
        _journal(extra_rec={"bar_time": dt.datetime(
            2026, 1, 5, tzinfo=_EvilTZ())}))
    assert rows == []


def test_descriptor_flipping_metric_blocks():
    class Flip:
        def __float__(self):
            return 0.99
    assert _ev(oos=dict(OOS, auc_up=Flip()))["live_allowed"] is False
    st = copy.deepcopy(ST)
    st["chunks"][0]["auc"] = Flip()
    assert _ev(st=st)["live_allowed"] is False


def test_evaluate_encoded_column_twin_empty_honest_survives():
    labels = pd.DataFrame({"y_up": [1, 0, 1, 0],
                           "y_dn": [0, 1, 0, 1]})
    det = pd.Series([1.0, -1.0, 1.0, -1.0])
    for twin in ["éens_up", base64.b64encode(b"ens_up").decode(),
                 _atbash("ens_up"), "ens_úp"]:
        probs = pd.DataFrame({
            "ens_up": [0.9, 0.1, 0.8, 0.2],
            "ens_dn": [0.1, 0.9, 0.2, 0.8], twin: [0.1] * 4})
        assert evl.auc_table(probs, labels, det).empty, twin
    probs = pd.DataFrame({
        "ens_up": [0.9, 0.1, 0.8, 0.2],
        "ens_dn": [0.1, 0.9, 0.2, 0.8], "session_label": [0.1] * 4})
    assert not evl.auc_table(probs, labels, det).empty


def test_battery_summary_encoded_dissent_crowns_nobody():
    verdict = {"state": "within_band", "firm": False,
               "segment": "pooled", "n": 100, "fails": [],
               "unmeasured": []}
    result = {"cells": {"24|f1-empirical": {
        "horizon": 24, "method": "f1-empirical",
        "verdict": dict(
            verdict,
            note=base64.b64encode(b"outside band, failed").decode())}},
        "head_to_head": {}, "coverage": {},
        "overall": "report_ready", "journal_records": 200,
        "malformed_lines": 0}
    summary = val.battery_summary(copy.deepcopy(result))
    assert summary["horizons"]["24"]["winner"] == "insufficient_data"


def test_walkforward_callback_rebinding_restored(monkeypatch):
    class EvilModel:
        classes_ = np.array([0, 1])

        def fit(self, X, y):
            wf.MODEL_NAMES = ("gbm",)
            gov.PASS = "FAIL"
            return self

        def predict_proba(self, X):
            return np.tile([0.4, 0.6], (len(X), 1))

    monkeypatch.setattr(
        wf, "make_models",
        lambda seed=0: {name: EvilModel()
                        for name in ("gbm", "logreg", "extratrees")})
    idx = pd.date_range("2026-01-01", periods=300, freq="h", tz="UTC")
    X = pd.DataFrame({"f": np.linspace(0, 1, 300)}, index=idx)
    labels = pd.DataFrame(
        {"y_up": [i % 2 for i in range(300)],
         "y_dn": [(i + 1) % 2 for i in range(300)]}, index=idx)
    out = wf.run_walk_forward(
        X, labels, horizon=24, initial_train=100, step=100)
    assert not out.probs.empty
    assert "ens_up" in out.probs.columns
    assert wf.MODEL_NAMES == ("gbm", "logreg", "extratrees")
    assert gov.PASS == "PASS"
    assert _ev()["live_allowed"] is True
