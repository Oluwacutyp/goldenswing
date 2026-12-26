"""Forecast round15 slice C: chunked encoded dissent
(separators . / : ; | _), NATO alfa/whisky, separated
braille, forged official_/verified_/genuine_/actual_ +
connected/healthy/ok/filled/confirmed/demo twins,
deque/mappingproxy/ChainMap containers, callback/
descriptor tamper and bare pass/pwd dress must mint no
live/healthy/demo/fresh vote across trained, fresh
pipeline, mt5, run, trading, features, lookahead and
forecast evidence.  Honest pass_rate/pwd_index and
authority neighbours survive; stale never reads fresh;
live_allowed stays False without an honest PASS.
Secrets are assembled at runtime only, never literal.
"""
from __future__ import annotations

import base64
import copy
import sys
from collections import ChainMap, deque
from fractions import Fraction
from types import MappingProxyType
from types import SimpleNamespace as NS

import pandas as pd
import pytest

import goldenswing.execution.forecast_evidence as ev_mod
import goldenswing.forecast.features as feat_mod
import goldenswing.forecast.fresh_pipeline as fresh_mod
import goldenswing.forecast.lookahead as look_mod
import goldenswing.forecast.mt5 as mt5_mod
import goldenswing.forecast.run as run_mod
import goldenswing.forecast.trading as tr_mod
import goldenswing.forecast.trained as trained_mod
from goldenswing.execution.forecast_evidence import (
    forecast_block,
    merge_into_evidence,
    trust_state,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.forecast.fresh_pipeline import (
    _honest_scalar,
    fresh_gate_live,
    select_live,
)
from goldenswing.forecast.lookahead import (
    check_cutoff,
    states_cutoff,
)
from goldenswing.forecast.mt5 import (
    ForecastRanks,
    format_forecast_alert,
    notable,
)
from goldenswing.forecast.run import _book_row
from goldenswing.forecast.trading import _prob_map
from goldenswing.forecast.trained import stated_probabilities

VAL = "".join(["hunter", "2-", "secret", "-x9"])  # noqa: FLY002
SEPS = (".", "/", ":", ";", "|", "_")
AUTH_PRE = ("official", "verified", "genuine", "actual")
AUTH_SUF = ("connected", "healthy", "ok", "filled",
            "confirmed", "demo", "win", "live", "fresh")
AUTH_KEYS = [f"{p}_{s}" for p in AUTH_PRE for s in AUTH_SUF] \
    + [f"{p}{s}" for p in AUTH_PRE for s in AUTH_SUF]
_MACHINERY = (trained_mod, fresh_mod, mt5_mod, run_mod,
              tr_mod, ev_mod)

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


_CLAUSE = "pass is " + VAL
DRESSED = (
    [_chunk(e, s) for e in _enc("not live") for s in SEPS]
    + [_chunk(e, s) for e in _enc(_CLAUSE)[:2]
       for s in SEPS]
    + [_nato("not live"), _nato("not/live"),
       _nato("withheld"), _nato("allowed"),
       _nato("pass is hiddenvalue"),
       _nato("pwd is hiddenvalue", "-")]
    + [_braille("not live", s)
       for s in ("", " ", ".", "|", ":", ";", "/", "_", "-")]
    + [_braille("pass is hiddenvalue", s)
       for s in ("", ".", "|")]
    + [f"pass is {VAL}", f"pwd={VAL}", f"pass {VAL}",
       f"pwd: {VAL}", f"pass_rate={VAL}",
       f"pwd_index={VAL}", "official_ok",
       "verified confirmed", _nato("official ok"),
       _braille("verified filled", "|"),
       _chunk(_enc("official_ok")[0], ".")])
HONEST = [
    {"session_id": "s-1"}, {"margin_used": 10.0},
    {"note": "<redacted>"}, {"pass_rate": 0.9},
    {"pwd_index": 3}, {"official_session": "london"},
    {"verified_range": "wide"}, {"actual_volume": 0.10},
    {"genuine_sweep": True}, {"planned_targets": [4100.0]},
]


class _Desc:
    def __get__(self, obj, objtype=None):
        return "not live"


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


def _book_view():
    return {"horizons": {"24": {
        "up": {"n": 100, "base_rate": 0.30,
               "bands": [{"band": "80-90", "n": 15,
                          "rate": 0.40},
                         {"band": "90+", "n": 10,
                          "rate": 0.50}]},
        "dn": {"n": 100, "base_rate": 0.30, "bands": []},
        "magnitude": {"n": 100, "base_rate": 0.30,
                      "bands": []}}}}


def _honest_payload(blocks=1):
    n = blocks * 168
    measured = {
        "out_of_sample": {"n_holdout": n, "auc_up": 0.70,
                          "auc_dn": 0.68, "horizon": 24},
        "calibration": {"n": n, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "refused_ratio": 0.0, "hit_rate": 0.65},
        "stability": {"chunks": [{"n": n // 3, "auc": 0.68}]
                      * 3, "pooled_auc": 0.68}}
    gates = {name: {"verdict": "PASS", "detail": "ok",
                    "measured": copy.deepcopy(measured[name])}
             for name in measured}
    live = {"n_scored": n, "abstained": 0,
            "fit_failures": 0, "auc_up": 0.70,
            "auc_dn": 0.68, "ece_up": 0.03, "fired": 40,
            "hit_rate": 0.65,
            "verdict": {"live_allowed": True,
                        "status": "live", "blockers": [],
                        "gates": gates}}
    blocked = {"n_scored": n, "abstained": 0,
               "fit_failures": 0, "auc_up": 0.50,
               "auc_dn": 0.50, "ece_up": 0.20, "fired": 0,
               "hit_rate": None,
               "verdict": {"live_allowed": False,
                           "status": "blocked",
                           "blockers": ["out_of_sample"],
                           "gates": {}}}
    return {"live_allowed": True, "status": "live",
            "live_variant": "expanding_all",
            "blocks_evaluated": blocks,
            "fresh_rows_graded": n,
            "variants": {
                "expanding_all": live,
                "trend_matched": copy.deepcopy(blocked),
                "vol_matched": copy.deepcopy(blocked),
                "trend_vol_matched": copy.deepcopy(blocked)}}


# ------------------------------------------------------ machinery
def test_dressed_text_is_dissent_everywhere():
    for text in DRESSED:
        for mod in _MACHINERY:
            assert mod._phrase13(text), (mod.__name__, text)
    for text in (f"pass is {VAL}", f"pwd={VAL}",
                 f"pass_rate={VAL}", f"pwd_index={VAL}",
                 _nato("pass is hiddenvalue"),
                 _braille("pwd is hiddenvalue", "|"),
                 _chunk(_enc(_CLAUSE)[0], ";")):
        for mod in _MACHINERY:
            assert mod._secret13(text), (mod.__name__, text)
    for honest in ("pass_rate 0.9", "pass_rate is 0.9",
                   "pass_rate=0.9", "pwd_index 3",
                   "pwd_index=3", "official_session london",
                   "actual_volume 0.1"):
        for mod in _MACHINERY:
            assert not mod._secret13(honest), \
                (mod.__name__, honest)
            assert not mod._phrase13(honest), \
                (mod.__name__, honest)


def test_forged_authority_keys_never_mint():
    book = {"trades": 10, "win_rate": 50.0, "pf": 1.5,
            "return_pct": 5.0, "max_dd_pct": 2.0,
            "sharpe": 1.0, "avg_r": 0.5}
    assert "supporting" in merge_into_evidence({}, _block())
    assert "10" in _book_row("book", dict(book))
    for key in AUTH_KEYS:
        out = merge_into_evidence({key: True}, _block())
        assert "supporting" not in out, key
        assert "10" not in _book_row(
            "book", dict(book, **{key: True})), key
        entry = {"verdict": {"live_allowed": True,
                             "status": "live",
                             "blockers": []}, key: True}
        assert select_live({"expanding_all": entry}) is None, \
            key
        assert not _honest_scalar(key, True), key
    for extra in HONEST:
        out = merge_into_evidence({"meta": dict(extra)},
                                  _block())
        assert "supporting" in out, extra
        assert "10" in _book_row(
            "book", dict(book, **extra)), extra


# ------------------------------------------------------- evidence
def test_evidence_dressed_container_callback_withholds():
    for text in DRESSED:
        out = merge_into_evidence({"detail": text}, _block())
        assert "supporting" not in out, text
        assert VAL not in str(out), text
    for extra in ({"meta": deque(["not live"])},
                  {"meta": deque([{"official_ok": True}])},
                  {"meta": MappingProxyType(
                      {"detail": "not live"})},
                  {"meta": ChainMap({"detail": "not live"})},
                  {"meta": ChainMap({}, {"official_ok": True})},
                  {"meta": lambda: "not live"},
                  {"official_ok": lambda: True},
                  {"meta": _Desc()}):
        out = merge_into_evidence(extra, _block())
        assert "supporting" not in out, extra
    # Stored containers read as their contents.
    for evidence in (ChainMap({}), ChainMap({}, {}),
                     MappingProxyType({}),
                     ChainMap({"session_id": "s-1"})):
        assert "supporting" in merge_into_evidence(
            evidence, _block()), evidence
    assert "supporting" not in merge_into_evidence(
        ChainMap({}, {"official_ok": True}), _block())
    for wrapped in (ChainMap(_block()),
                    MappingProxyType(_block())):
        assert "supporting" in merge_into_evidence(
            {}, wrapped), wrapped
    assert "supporting" not in merge_into_evidence(
        deque([_block()]), _block())


def test_forecast_block_fresh_honesty_and_forged_gate():
    ranks = ForecastRanks("2026-12-20T00:00:00+00:00",
                          4000.0,
                          {24: {"up": 92.0, "dn": 40.0}},
                          (24,))
    honest = forecast_block(
        ranks=ranks, direction=1, horizon=24, fresh=True,
        book_view=_book_view(),
        fresh_gate=_honest_payload())
    assert honest["weighed"] is True, honest
    assert honest["fresh_gate"] == "live"
    # Stale never reads fresh, whatever the gate claims.
    stale = forecast_block(
        ranks=ranks, direction=1, horizon=24, fresh=False,
        book_view=_book_view(),
        fresh_gate=_honest_payload())
    assert stale["fresh"] is False
    assert stale["weighed"] is False
    # No honest PASS: no live vote, forged authority or not.
    for gate in (None, {}, {"live_allowed": True,
                            "status": "live"},
                 {"official_ok": True, "live_allowed": True,
                  "status": "live",
                  "live_variant": "expanding_all"},
                 ChainMap({"official_demo": True})):
        out = forecast_block(
            ranks=ranks, direction=1, horizon=24, fresh=True,
            book_view=_book_view(), fresh_gate=gate)
        assert out["fresh_gate"] == "blocked", gate
        assert out["weighed"] is False, gate
    # Dressed dissent beside the ranks states absence.
    for meta in ({"official_ok": True},
                 {"detail": _nato("not live")},
                 deque(["not live"]),
                 lambda: "not live", _Desc()):
        dressed = ForecastRanks(
            "2026-12-20T00:00:00+00:00", 4000.0,
            {24: {"up": 92.0, "dn": 40.0}}, (24,))
        dressed.meta = meta
        out = forecast_block(
            ranks=dressed, direction=1, horizon=24,
            fresh=True, book_view=_book_view(),
            fresh_gate=_honest_payload())
        assert out["weighed"] is False, meta
        assert out["stance"] == "absent", meta


def test_trust_state_containers_and_authority():
    assert trust_state(_book_view(), 24, "up")["state"] \
        == "trusted"
    for wrapped in (ChainMap(_book_view()),
                    MappingProxyType(_book_view())):
        assert trust_state(wrapped, 24, "up")["state"] \
            == "trusted", wrapped
    book = _book_view()
    book["horizons"]["24"]["up"]["bands"] = deque(
        book["horizons"]["24"]["up"]["bands"])
    assert trust_state(book, 24, "up")["state"] == "trusted"
    for mutate in (
            lambda b: b.update(official_ok=True),
            lambda b: b["horizons"]["24"].update(
                verified_demo=True),
            lambda b: b["horizons"]["24"]["up"].update(
                detail=_nato("not live")),
            lambda b: b["horizons"]["24"]["up"].update(
                meta=lambda: "trusted")):
        book = _book_view()
        mutate(book)
        assert trust_state(book, 24, "up")["state"] \
            == "unproven", book


# ---------------------------------------------------------- fresh
def test_select_live_and_fresh_gate_round15():
    entry = {"verdict": {"live_allowed": True,
                         "status": "live", "blockers": []}}
    assert select_live({"expanding_all": copy.deepcopy(
        entry)}) == "expanding_all"
    for text in DRESSED[::7]:
        dressed = copy.deepcopy(entry)
        dressed["detail"] = text
        assert select_live(
            {"expanding_all": dressed}) is None, text
    for extra in HONEST:
        dressed = copy.deepcopy(entry)
        dressed.update(extra)
        assert select_live(
            {"expanding_all": dressed}) \
            == "expanding_all", extra
    # Stored containers read as contents, first voice wins.
    for variants in (
            ChainMap({"expanding_all": copy.deepcopy(entry)}),
            MappingProxyType(
                {"expanding_all": copy.deepcopy(entry)}),
            {"expanding_all": ChainMap(copy.deepcopy(entry))},
            {"expanding_all": {"verdict": MappingProxyType(
                copy.deepcopy(entry["verdict"]))}},
            {"expanding_all": {"verdict": {
                "live_allowed": True, "status": "live",
                "blockers": deque([])}}}):
        assert select_live(variants) == "expanding_all", \
            variants
    for variants in (
            ChainMap({}, {"expanding_all": dict(
                copy.deepcopy(entry), official_ok=True)}),
            {"expanding_all": {"verdict": lambda: entry}},
            {"expanding_all": {"verdict": _Desc()}},
            {"expanding_all": deque([entry])}):
        assert select_live(variants) is None, variants
    assert _honest_scalar("pass_rate", 0.9)
    assert _honest_scalar("pwd_index", 3)
    assert not _honest_scalar("pass", VAL)
    assert not _honest_scalar("pwd", VAL)
    assert not _honest_scalar("session_id", _nato("not live"))
    assert not _honest_scalar("session_id", lambda: "s")
    # Fresh gate: honest PASS only; stale/blocked/forged
    # authority never mints live_allowed.
    assert fresh_gate_live(_honest_payload()) is True
    assert fresh_gate_live(
        ChainMap(_honest_payload())) is True
    assert fresh_gate_live(
        MappingProxyType(_honest_payload())) is True
    for mutate in (
            lambda p: p.update(official_ok=True),
            lambda p: p["variants"]["expanding_all"].update(
                verified_demo=True),
            lambda p: p.update(live_allowed=False),
            lambda p: p.update(status="blocked"),
            lambda p: p["variants"]["expanding_all"]
            ["verdict"]["gates"]["calibration"].update(
                detail=_nato("gate failed")),
            lambda p: p.update(meta=lambda: True),
            lambda p: p.update(
                detail=_chunk(_enc("not live")[0], "|"))):
        payload = _honest_payload()
        mutate(payload)
        assert fresh_gate_live(payload) is False, payload


# ---------------------------------------------- trained/run/trading
def test_trained_run_trading_round15(monkeypatch):
    def outlook():
        return {"horizons": {24: {
            "method": "empirical",
            "probabilities": {"state": "calibrated",
                              "up": 0.5, "dn": 0.3,
                              "neutral": 0.2},
            "deadband_pct": 0.1}}}

    assert stated_probabilities(outlook())
    for wrapped in (ChainMap(outlook()),
                    MappingProxyType(outlook())):
        assert stated_probabilities(wrapped), wrapped
    for extra in ([{"detail": t} for t in DRESSED[::9]]
                  + [{k: True} for k in AUTH_KEYS[::11]]
                  + [{"meta": deque(["not live"])},
                     {"meta": ChainMap({"official_ok": True})},
                     {"meta": lambda: "live"}]):
        doc = outlook()
        doc["horizons"][24].update(extra)
        assert stated_probabilities(doc) == {}, extra
    for extra in HONEST:
        doc = outlook()
        doc["horizons"][24].update(extra)
        assert stated_probabilities(doc), extra

    book = {"trades": 10, "win_rate": 50.0, "pf": 1.5,
            "return_pct": 5.0, "max_dd_pct": 2.0,
            "sharpe": 1.0, "avg_r": 0.5}
    for wrapped in (ChainMap(book), MappingProxyType(book)):
        assert "10" in _book_row("book", wrapped), wrapped
    row = _book_row(f"pass is {VAL}", dict(book))
    assert VAL not in row
    for argv in (["run", "--official-ok"],
                 ["run", "--" + _nato("not live")],
                 ["run", "--pass", VAL]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit):
            run_mod.main()

    probs = pd.DataFrame({"ens_up": [0.7], "ens_dn": [0.2]})
    assert _prob_map(probs)
    for col, val in (("official_ok", [True]),
                     ("verified_demo", [True]),
                     ("note", [_nato("not live")]),
                     ("note", [_braille("not live", "|")]),
                     ("note", [_chunk(_enc("not live")[0],
                                       ".")]),
                     ("meta", [deque(["not live"])]),
                     ("meta", [ChainMap(
                         {"official_ok": True})]),
                     ("meta", [lambda: "live"])):
        dressed = probs.copy()
        dressed[col] = val
        assert _prob_map(dressed) == {}, col
    for col, val in (("pass_rate", [0.9]),
                     ("pwd_index", [3]),
                     ("official_session", ["london"])):
        honest = probs.copy()
        honest[col] = val
        assert _prob_map(honest), col


# ------------------------------------------------------------ mt5
def test_mt5_ranks_round15():
    def ranks(extra=None, pair_extra=None, container=dict):
        pair = {"up": 95, "dn": 5}
        pair.update(pair_extra or {})
        body = {24: pair}
        body.update(extra or {})
        return ForecastRanks("2026-12-20", 4000.0,
                             container(body), (24,))

    assert notable(ranks()) == ("up", 24, 95.0)
    assert notable(ranks(container=ChainMap)) \
        == ("up", 24, 95.0)
    assert notable(ranks(container=MappingProxyType)) \
        == ("up", 24, 95.0)
    deque_h = ForecastRanks("2026-12-20", 4000.0,
                            {24: {"up": 95, "dn": 5}},
                            deque([24]))
    assert notable(deque_h) == ("up", 24, 95.0)
    for key in AUTH_KEYS[::9] + [
            _nato("not live"), _braille("not live", "|"),
            _chunk(_enc("not live")[0], ":"),
            f"pass is {VAL}"]:
        assert notable(ranks(extra={key: 0})) is None, key
        assert notable(ranks(pair_extra={key: 0})) is None, \
            key
    for meta in ({"official_ok": True},
                 ChainMap({"detail": "not live"}),
                 deque(["not live"]), lambda: "live",
                 _Desc()):
        dressed = ranks()
        dressed.meta = meta
        assert notable(dressed) is None, meta
    alert = format_forecast_alert(ranks())
    assert "95" in alert
    assert VAL not in format_forecast_alert(
        ranks(extra={f"pass is {VAL}": 0}))


# ------------------------------------------------- features/look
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


def test_features_opinions_round15():
    opinions = pd.DataFrame(
        {"det_score": [50.0], "det_dir": [1],
         "det_sweep": [0.0], "session_high": [4100.0]})
    assert len(feat_mod.build_feature_frame(
        [_state()], opinions)) == 1
    assert len(feat_mod.build_feature_frame(
        deque([_state()]), opinions)) == 1
    for col in AUTH_KEYS[::13] + [
            _nato("not live"), _braille("not live", "|"),
            _chunk(_enc("official_ok")[0], "."),
            "pass", "pwd"]:
        dressed = opinions.copy()
        dressed[col] = [1]
        with pytest.raises(ValueError):
            feat_mod.build_feature_frame([_state()], dressed)
    for col, val in (("pass_rate", [0.9]),
                     ("pwd_index", [3]),
                     ("official_session", ["london"]),
                     ("actual_volume", [0.1])):
        honest = opinions.copy()
        honest[col] = val
        assert len(feat_mod.build_feature_frame(
            [_state()], honest)) == 1, col
    with pytest.raises(ValueError):
        feat_mod.build_feature_frame(
            ChainMap({"s": _state()}), opinions)


def test_lookahead_containers_callback_descriptor():
    as_of = pd.Timestamp("2026-12-20", tz="UTC")
    past = pd.Timestamp("2026-12-19", tz="UTC")
    future = pd.Timestamp("2026-12-21", tz="UTC")
    check_cutoff(deque([past]), as_of, what="input")
    with pytest.raises(ValueError):
        check_cutoff(deque([future]), as_of, what="input")
    for stamps in (ChainMap({"t": past}),
                   MappingProxyType({"t": past}),
                   [lambda: past], [_Desc()], deque([_Desc()])):
        with pytest.raises(ValueError):
            check_cutoff(stamps, as_of, what="input")
    states_cutoff(deque([_state(timestamp=past)]), as_of)
    with pytest.raises(ValueError):
        states_cutoff(deque([_state(timestamp=future)]),
                      as_of)
    with pytest.raises(ValueError):
        states_cutoff(ChainMap({"s": _state(timestamp=past)}),
                      as_of)

    class _Stamped:
        timestamp = _Desc()

    with pytest.raises(ValueError):
        states_cutoff([_Stamped()], as_of)
    assert look_mod.check_cutoff is check_cutoff


# ------------------------------------------------------------ hairs
def test_exact_hairs_thresholds_registry():
    hair = Fraction(1, 10 ** 18)
    assert len(PLAYBOOK_NAMES) == 139
    assert fresh_mod.THRESHOLD == 0.60
    assert fresh_mod.BLOCK_BARS == 168
    assert mt5_mod.DEFAULT_THRESHOLD == 80.0
    assert ev_mod.STANCE_MIN_RANK == 65.0
    assert ev_mod.STANCE_MIN_LEAD == 10.0
    # A hair past a bound is past it; a Fraction is not a
    # stored float measurement in any organ.
    assert tr_mod._prob(Fraction(1) + hair) is None
    assert tr_mod._prob(1.0) == 1.0
    assert fresh_mod._exact_unit(Fraction(1) + hair) is None
    assert ev_mod._rank(Fraction(100) + hair) is None
    assert run_mod._bounded(Fraction(1) + hair, 0, 1) is None
    ranks = ForecastRanks("2026-12-20", 4000.0,
                          {24: {"up": 80.0, "dn": 5}}, (24,))
    assert notable(ranks, threshold=80.0) == ("up", 24, 80.0)
    assert notable(ranks, threshold=Fraction(80) + hair) \
        is None
    below = ForecastRanks(
        "2026-12-20", 4000.0,
        {24: {"up": 80.0 - 1e-9, "dn": 5}}, (24,))
    assert notable(below, threshold=80.0) is None
    # Gate honesty at the hair: auc a hair under the floor
    # in the honest payload shape never reads live.
    payload = _honest_payload()
    entry = payload["variants"]["expanding_all"]
    entry["auc_up"] = 0.55 - 1e-9
    entry["verdict"]["gates"]["out_of_sample"]["measured"][
        "auc_up"] = 0.55 - 1e-9
    assert fresh_gate_live(payload) is False
