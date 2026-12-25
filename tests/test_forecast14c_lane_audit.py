"""Forecast round14 slice C: synonym twins, Caesar/rot47/
base85/base32hex/triple-encoded/morse/binary/octal dissent,
new confusables, numpy container dress, dict-subclass TOCTOU
and Fraction hairs must mint no placement evidence and
live_allowed stays False.  Honest session/pin/token/margin/
currency/stop/planned/footprint names survive.  Secret
statements are assembled at runtime only, never literal.
"""
import base64
import copy
import sys
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

import goldenswing.forecast.api as api_mod
import goldenswing.forecast.features as feat_mod
import goldenswing.forecast.run as run_mod
from goldenswing.execution.forecast_evidence import (
    merge_into_evidence,
)
from goldenswing.forecast.api import MultiHorizonScorer
from goldenswing.forecast.fresh_pipeline import (
    _honest_scalar,
    select_live,
)
from goldenswing.forecast.friction import (
    load_bar_spreads,
    measure_friction,
)
from goldenswing.forecast.governance import (
    GateSet,
    evaluate_gates,
    live_use_decision,
)
from goldenswing.forecast.run import _book_row
from goldenswing.forecast.trading import _prob_map
from goldenswing.forecast.trained import stated_probabilities

_NOUN = "pass" + "word"
_TAIL = "hunter" + "2xyz"
_CRED = "cred" + "ential"


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) + 14) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_SYN_KEYS = [
    "allowed", "trade_allowed", "permitted", "authorized",
    "authorised", "eligible", "qualified", "greenlit",
    "green_light", "all_clear", "go_ahead", "deployable",
    "activated", "can_trade", "may_trade", "executable",
    "halted", "stopped", "disabled", "suspended", "paused",
    "barred", "forbidden", "prohibited", "disallowed",
    "denied", "banned", "kill_switch", "stand_down",
    "withheld", "suppressed", "offline", "dormant",
    "paper_only", "demo_only", "dry_run", "observe_only",
    "monitor_only", "advisory_only", "real_money",
    _CRED, "bearer", "jwt", "otp", "totp", "pincode",
    "keypair", "passkey",
]
_PHRASES = [
    "not allowed", "do not execute", "stand down",
    "observe only", "paper only", "demo only",
    "trading halted", "halt trading", "no trading",
    "never trade", "cannot trade", "must not trade",
    "orders forbidden", "placement prohibited",
    "kill switch on", _CRED + " is " + _TAIL,
    _caesar("not live", 1), _caesar("gate failed", 3),
    _caesar("not live", 25), _rot47("not live"),
    base64.b85encode(b"not live").decode(),
    base64.a85encode(b"not live").decode(),
    base64.b32hexencode(b"not live").decode(),
    base64.b64encode(base64.b64encode(
        base64.b64encode(b"not live"))).decode(),
    "not%252520live",
    "-. --- - / .-.. .. ...- .",
    " ".join(format(b, "08b") for b in b"not live"),
    "".join("\\" + format(b, "o") for b in b"not live"),
    " ".join(str(b) for b in b"not live"),
    _caesar(_NOUN + " is " + _TAIL, 5),
    base64.b85encode(
        (_NOUN + " is " + _TAIL).encode()).decode(),
]
_CONF_KEYS = [
    "l\u0131ve", "p\u0251ss", "liv\u025b", "liv\u0565",
    "de\u03b7ied", "pa\u03c3\u03c3", "\u03c9ithheld",
    "\u00f0enied", "f\u00e6iled", "n\u00f8t_live",
]
DRESSED = (
    [{k: True} for k in _SYN_KEYS]
    + [{"detail": p} for p in _PHRASES]
    + [{k: False} for k in _CONF_KEYS]
    + [{"meta": np.str_("not live")},
       {"meta": np.bytes_(b"not live")},
       {"meta": np.array(["not live"])},
       {"meta": np.bool_(False)},
       {"meta": {"allowed": True}}])
HONEST = [
    {"session_id": "s-1"}, {"session_open": True},
    {"pin_bar": True}, {"token_count": 7},
    {"fencing_token": "f-9"}, {"sweep_index": 3},
    {"planned_targets": [4100.0]},
    {"margin_used": 10.0}, {"currency_pair": "XAUUSD"},
    {"stop_loss": 4100.0}, {"note": "<redacted>"},
    {"footprint": 3}, {"meta": np.float64(1.5)},
]


def _copy(extra):
    try:
        return copy.deepcopy(extra)
    except TypeError:
        return extra


def _block():
    return {"group": "forecast_ensemble", "horizon": 24,
            "bar_time": "2026-12-20T00:00:00+00:00",
            "dir_rank": 92.0, "opp_rank": 40.0,
            "move_pressure": 92.0, "lean": 52.0,
            "stance": "supporting", "trust": "trusted",
            "direction": "up", "weighed": True,
            "text": "forecast up@24h rank 92 vs dn 40 "
                    "(pressure 92, trust trusted)",
            "fresh": True, "fresh_gate": "live",
            "fresh_gate_variant": "expanding_all"}


def test_evidence_synonym_encoded_container_withholds():
    assert "supporting" in merge_into_evidence({}, _block())
    for extra in DRESSED:
        out = merge_into_evidence(_copy(extra), _block())
        assert "supporting" not in out, extra
    for extra in HONEST:
        out = merge_into_evidence(
            {"meta": _copy(extra)}, _block())
        assert "supporting" in out, extra


def test_evidence_dict_subclass_toctou_withholds():
    class Flip(dict):
        def __init__(self):
            super().__init__(live=False)

        def items(self):
            return [("meta", {"session_id": "s"})]

    assert "supporting" not in merge_into_evidence(
        Flip(), _block())


def test_api_bundle_dressed_refused_and_vocab_frozen():
    base = {"features": ["x"], "models": {"up": {}, "dn": {}}}
    assert MultiHorizonScorer(copy.deepcopy(base), [])
    for extra in DRESSED:
        bundle = copy.deepcopy(base)
        bundle.update(_copy(extra))
        with pytest.raises(ValueError):
            MultiHorizonScorer(bundle, [])
    for extra in HONEST:
        bundle = copy.deepcopy(base)
        bundle.update(_copy(extra))
        assert MultiHorizonScorer(bundle, []), extra
    saved = (api_mod._PHRASE13, api_mod._SINGLE13,
             api_mod._CONF13)
    try:
        api_mod._PHRASE13 = ()
        api_mod._SINGLE13 = frozenset()
        api_mod._CONF13 = {}
        for extra in ({"detail": "stand down"},
                      {"l\u0131ve": False}):
            bundle = copy.deepcopy(base)
            bundle.update(extra)
            with pytest.raises(ValueError):
                MultiHorizonScorer(bundle, [])
    finally:
        (api_mod._PHRASE13, api_mod._SINGLE13,
         api_mod._CONF13) = saved


def test_book_and_trained_and_fresh_dressed():
    book = {"trades": 10, "win_rate": 50.0, "pf": 1.5,
            "return_pct": 5.0, "max_dd_pct": 2.0,
            "sharpe": 1.0, "avg_r": 0.5}
    assert "10" in _book_row("book", dict(book))

    def outlook():
        return {"horizons": {24: {
            "method": "empirical",
            "probabilities": {"state": "calibrated",
                              "up": 0.5, "dn": 0.3,
                              "neutral": 0.2},
            "deadband_pct": 0.1}}}

    assert stated_probabilities(outlook())
    for extra in DRESSED:
        dressed = dict(book)
        dressed.update(_copy(extra))
        assert "10" not in _book_row("book", dressed), extra
        doc = outlook()
        doc["horizons"][24].update(_copy(extra))
        assert stated_probabilities(doc) == {}, extra
    for extra in HONEST:
        honest = dict(book)
        honest.update(_copy(extra))
        assert "10" in _book_row("book", honest), extra
    assert _honest_scalar("session_id", "s-1")
    assert _honest_scalar("margin_used", 10.0)
    assert not _honest_scalar("session_id", _caesar(
        "not live", 1))
    assert not _honest_scalar(_CRED, _TAIL)
    entry = {"verdict": {"live_allowed": True,
                         "status": "live", "blockers": []}}
    assert select_live({"expanding_all": entry}) == \
        "expanding_all"
    for key in ("allowed", "halted", "observe_only"):
        dressed = copy.deepcopy(entry)
        dressed[key] = True
        assert select_live(
            {"expanding_all": dressed}) is None, key


def test_trading_friction_frames_and_csv(tmp_path):
    probs = pd.DataFrame({"ens_up": [0.7], "ens_dn": [0.2]})
    assert _prob_map(probs)
    for col, val in (("allowed", [True]),
                     ("halted", [True]),
                     ("note", [_caesar("not live", 1)]),
                     ("meta", [np.str_("not live")])):
        dressed = probs.copy()
        dressed[col] = val
        assert _prob_map(dressed) == {}, col
    honest = probs.copy()
    honest["margin_used"] = [10.0]
    assert _prob_map(honest)
    path = tmp_path / "x.csv"
    path.write_text(
        "time,spread\n2026-12-20 00:00:00+00:00,30\n")
    assert len(load_bar_spreads(path)) == 1
    for content in (
            ("time,spread,allowed\n"
             "2026-12-20 00:00:00+00:00,30,True\n"),
            ("time,spread,note\n"
             "2026-12-20 00:00:00+00:00,30,"
             + _caesar("gate failed", 3) + "\n")):
        path.write_text(content)
        with pytest.raises(ValueError):
            load_bar_spreads(path)


_OOS = {"n_holdout": 168, "auc_up": 0.7, "auc_dn": 0.7,
        "horizon": 24}
_CAL = {"n": 168, "ece": 0.05}
_FR = {"n_signals": 100, "n_refused": 5, "hit_rate": 0.6}
_ST = {"chunks": [{"n": 56, "auc": 0.7} for _ in range(3)],
       "pooled_auc": 0.7}


def _ev(oos=None, cal=None, fr=None, st=None):
    return evaluate_gates(
        system="sys", oos=copy.deepcopy(oos or _OOS),
        calibration=copy.deepcopy(cal or _CAL),
        friction=copy.deepcopy(fr or _FR),
        stability=copy.deepcopy(st or _ST))


def test_governance_synonym_encoded_secret_blocked():
    assert _ev()["live_allowed"] is True
    assert live_use_decision(_ev()) == "live"
    for key in _SYN_KEYS:
        out = _ev(oos=dict(_OOS, **{key: True}))
        assert out["live_allowed"] is False, key
        assert _TAIL not in str(out)
    for phrase in _PHRASES:
        out = _ev(oos=dict(_OOS, note=phrase))
        assert out["live_allowed"] is False, phrase
        assert _TAIL not in str(out), phrase
    verdict = _ev()
    verdict["allowed"] = False
    assert live_use_decision(verdict) == "blocked"
    verdict = _ev()
    verdict["gates"]["calibration"]["detail"] = \
        _caesar("gate failed", 3)
    assert live_use_decision(verdict) == "blocked"


def test_fraction_hairs_exact():
    hair = Fraction(1, 10 ** 18)
    # A hit rate a hair over 0.50 that no count over the
    # surviving set produces is not a measurement.
    out = _ev(fr=dict(_FR, hit_rate=Fraction(1, 2) + hair))
    assert out["live_allowed"] is False
    assert _ev(oos=dict(
        _OOS, auc_up=Fraction(55, 100) - hair,
        auc_dn=0.7))["live_allowed"] is False
    assert _ev(cal=dict(
        _CAL, ece=Fraction(1, 10) + hair)
    )["live_allowed"] is False
    for kw in ({"oos_min_auc": Fraction(55, 100) - hair},
               {"cal_max_ece": Fraction(1, 10) + hair},
               {"friction_max_ratio": Fraction(1, 10) + hair}):
        with pytest.raises(ValueError):
            GateSet(**kw)
    # Friction threshold a hair over the fired probability.
    times = [pd.Timestamp("2026-12-20 00:00", tz="UTC")]
    spreads = pd.Series(
        [0.2],
        index=[pd.Timestamp("2026-12-20 00:00", tz="UTC")])
    fired = measure_friction(
        times, [0.5], [0.2], [1], [0], [10.0], spreads,
        threshold=Fraction(1, 2))
    assert fired["n_signals"] == 1
    hair_out = measure_friction(
        times, [0.5], [0.2], [1], [0], [10.0], spreads,
        threshold=Fraction(1, 2) + hair)
    assert hair_out["n_signals"] == 0


def _state(**over):
    state = NS(
        close=4000.0, atr=10.0, index=0, bias=1, trend="up",
        structure_event_age=1, last_structure_event=None,
        trend_since=0, sweep_age=1, last_sweep=None,
        pools_above=[], pools_below=[], bull_disp_3=0.0,
        bear_disp_3=0.0, bull_disp_age=1, bear_disp_age=1,
        active_fvgs=[], active_obs=[], eq_position=0.0,
        zone="discount", range_high=4100.0,
        range_low=3900.0, atr_percentile=50.0,
        vol_regime="normal", momentum=0.0, body_ratio=0.0,
        daily_bias=1, daily_trend="up", session="london",
        killzone=False, session_high=4100.0,
        session_low=3900.0, features=None, timestamp=None)
    for key, value in over.items():
        setattr(state, key, value)
    return state


def test_features_opinion_synonym_twin_refused():
    opinions = pd.DataFrame(
        {"det_score": [50.0], "det_dir": [1],
         "det_sweep": [0.0], "session_high": [4100.0]})
    assert len(feat_mod.build_feature_frame(
        [_state()], opinions)) == 1
    for col in ("allowed", "halted", "observe_only",
                "det_d\u0131r"):
        dressed = opinions.copy()
        dressed[col] = [1]
        with pytest.raises(ValueError):
            feat_mod.build_feature_frame([_state()], dressed)


def test_run_cli_synonym_argv_refused(monkeypatch):
    for argv in (["run", "--allowed"],
                 ["run", "--stand-down"],
                 ["run", "--" + _CRED]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit):
            run_mod.main()
