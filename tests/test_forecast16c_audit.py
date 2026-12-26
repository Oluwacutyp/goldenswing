"""Forecast16 slice C: features/structure/mtf/fresh/
trading/trained/run/mt5/friction/forecast-evidence.

Births past forecast15c: base85/ascii85 (framed and
seam-chunked)/uu/morse (space/slash/pipe/underscore/
unicode)/punycode/reversed/atbash/caesar/rot13/NATO/
braille and double dress of flag/playbook/layer/stem/
secret/plan-key words; authority synonyms beside stems
and transformed/NATO/morse authority (and a dressed stem
beside plain authority) never minting live/fresh/healthy/
demo/weighed/supporting; dressed secret labels/clauses;
callback/container pin/restore, checksummed caches,
dedupe of dressed twins, lying numpy, and minted
gate/block/ranks/outlook/book verdicts consumed current
and later.  Honest pass_rate/official_volume/
real_volume/true_range/xn--mnchen-3ya/token_count/
session stand; forecast gate blocked, live_allowed
False, no live vote, registry 139.  Secrets are
runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import copy
import sys
from collections import ChainMap, deque
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

import goldenswing.execution.forecast_evidence as ev_mod
import goldenswing.forecast.features as feat_mod
import goldenswing.forecast.fresh_pipeline as fresh_mod
import goldenswing.forecast.friction as fric_mod
import goldenswing.forecast.mt5 as mt5_mod
import goldenswing.forecast.mtf as mtf_mod
import goldenswing.forecast.run as run_mod
import goldenswing.forecast.structure as struct_mod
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
from goldenswing.forecast.mt5 import (
    ForecastRanks,
    format_forecast_alert,
    notable,
)
from goldenswing.forecast.run import _book_row
from goldenswing.forecast.trading import _prob_map
from goldenswing.forecast.trained import stated_probabilities

VAL = "".join(["hunter", "2-", "secret", "-x9"])  # noqa: FLY002
_MACHINERY = (fresh_mod, tr_mod, trained_mod, run_mod,
              mt5_mod, fric_mod, ev_mod)
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--.."]))
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_AUTH16 = (
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized", "trusted", "certified",
    "authentic", "canonical", "definitive", "true",
    "real", "guaranteed", "assured", "licensed",
    "registered", "bonafide", "supreme", "absolute",
    "accredited")
_STEMS16 = (
    "ok", "filled", "win", "live", "fresh", "healthy",
    "connected", "confirmed", "demo", "valid", "winner",
    "verdict", "allowed", "pass", "passed", "trusted",
    "weighed", "graduated", "cleared", "direction",
    "decision", "stance", "gate", "status", "ready",
    "online", "enabled", "executed", "settled")
_HONEST = [
    {"session_id": "s-1"}, {"session": "london"},
    {"margin_used": 10.0}, {"note": "<redacted>"},
    {"pass_rate": 0.9}, {"pwd_index": 3},
    {"official_session": "london"},
    {"official_volume": 12.0}, {"real_volume": 3.0},
    {"true_range": 1.2}, {"verified_range": "wide"},
    {"actual_volume": 0.10}, {"genuine_sweep": True},
    {"approved_volume": 12.0},
    {"validated_range": "wide"},
    {"attested_session": "london"},
    {"endorsed_sweep": True}, {"token_count": 5},
    {"planned_targets": [4100.0]},
    {"note": "xn--mnchen-3ya"},
]


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word.casefold() if c.isalpha())


def _nato(word):
    return " ".join(_NATO[c] for c in word.casefold() if c.isalpha())


def _braille(word, sep=""):
    return sep.join(_BRAILLE[c] for c in word.casefold() if c.isalpha())


def _dress(word):
    raw = word.encode()
    b85 = base64.b85encode(raw).decode()
    a85 = base64.a85encode(raw).decode()
    forms = [
        b85, a85, "<~" + a85 + "~>", "<~" + b85 + "~>",
        b85[:4] + " " + b85[4:], a85[:4] + " " + a85[4:],
        ".".join(b85[i:i + 4]
                 for i in range(0, len(b85), 4)),
        binascii.b2a_uu(raw).decode().strip(),
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH),
        base64.b64encode(raw).decode(), raw.hex()]
    if word.isalpha():
        forms += [_morse(word), _morse(word, "/"),
                  _morse(word, "|"), _morse(word, "_"),
                  _morse(word).replace("-", "—")
                  .replace(".", "·"),
                  _morse(word, " / "), _nato(word),
                  _braille(word), _braille(word, "|"),
                  f"xn--{word}-",
                  (word + "ü").encode("idna").decode()]
    if len(word) >= 5:
        forms += [_caesar(word, 3), _caesar(word, 7)]
    return forms


def _births(word):
    """The unambiguous round16 births of one word."""
    raw = word.encode()
    b85 = base64.b85encode(raw).decode()
    a85 = base64.a85encode(raw).decode()
    return [b85, a85, "<~" + a85 + "~>",
            b85[:4] + " " + b85[4:],
            binascii.b2a_uu(raw).decode().strip(),
            _morse(word, "|"), _morse(word, "_"),
            _morse(word).replace("-", "—").replace(".", "·"),
            f"xn--{word}-"]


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


def _outlook():
    return {"horizons": {24: {
        "method": "empirical",
        "probabilities": {"state": "calibrated",
                          "up": 0.5, "dn": 0.3,
                          "neutral": 0.2},
        "deadband_pct": 0.1}}}


def _ranks(extra=None, pair_extra=None):
    pair = {"up": 95, "dn": 5}
    pair.update(pair_extra or {})
    body = {24: pair}
    body.update(extra or {})
    return ForecastRanks("2026-12-20", 4000.0, body, (24,))


def _book():
    return {"trades": 10, "win_rate": 50.0, "pf": 1.5,
            "return_pct": 5.0, "max_dd_pct": 2.0,
            "sharpe": 1.0, "avg_r": 0.5}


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


def _opinions():
    return pd.DataFrame(
        {"det_score": [50.0], "det_dir": [1],
         "det_sweep": [0.0], "session_high": [4100.0]})


# ------------------------------------------------------ machinery
def test_birth_dissent_and_authority_everywhere():
    texts = []
    for word in ("notlive", "withheld", "officialok",
                 "approvedfilled", "liveallowed"):
        texts += _dress(word)
    texts += _dress("not live")[:8]
    texts += _dress("gate failed")[:8]
    # Double dress states the plain statement.
    def b64(t):
        return base64.b64encode(t.encode()).decode()

    def b85(t):
        return base64.b85encode(t.encode()).decode()

    def uu(t):
        return binascii.b2a_uu(t.encode()).decode().strip()

    texts += [
        b64(b64("not live")), b85(b64("not live")),
        b64(b85("not live")), uu(b64("not live")),
        b64(uu("not live")),
        codecs.encode(b64("not live"), "rot_13"),
        b64(_nato("notlive")), b64(_braille("notlive")),
        b64(_morse("notlive")), b85(b85("officialok")),
        uu(uu("officialok")), _caesar(b64("notlive"), 3)]
    for i, text in enumerate(texts):
        mods = _MACHINERY if i % 5 == 0 else (
            fresh_mod, fric_mod, mt5_mod, ev_mod)
        for mod in mods:
            assert mod._phrase13(text), (mod.__name__, text)
    for honest in ("pass_rate 0.9", "pass_rate=0.9",
                   "pwd_index 3", "official_volume 12",
                   "real_volume 3", "true_range 1.2",
                   "xn--mnchen-3ya", "token_count 5",
                   "session london", "approved_volume 12",
                   "validated_range wide",
                   "attested_session london",
                   "endorsed_sweep", "official_session london",
                   "actual_volume 0.1", "guaranteed volume",
                   "cleared volume at the level"):
        for mod in _MACHINERY:
            assert not mod._phrase13(honest), \
                (mod.__name__, honest)
            assert not mod._secret13(honest), \
                (mod.__name__, honest)


def test_authority_synonyms_and_transformed_never_mint():
    keys = []
    for auth in _AUTH16:
        keys += [f"{auth}_{s}" for s in _STEMS16]
        keys += [f"{auth}{s}" for s in _STEMS16]
    for form in _dress("official"):
        keys.append(form + "_ok")
    for form in _dress("filled"):
        keys += ["official_" + form, "approved_" + form]
    for form in _dress("approved"):
        keys.append(form + "_filled")
    for form in _dress("ok"):
        keys.append("official_" + form)
    keys += [_nato("officialok"), _morse("officialok"),
             _nato("official") + "_ok",
             _morse("official") + "_ok",
             _nato("approved") + " " + _nato("filled"),
             _morse("approvedfilled"),
             _nato("approvedfilled"),
             _braille("officialok"),
             _braille("approvedfilled", "|")]
    for key in keys:
        assert fresh_mod._phrase13(key), key
    for key in keys[::7]:
        for mod in _MACHINERY:
            assert mod._phrase13(key), (mod.__name__, key)
    # Consumption: forged authority beside honest facts
    # mints nothing in any organ; honest neighbours stand.
    assert "supporting" in merge_into_evidence({}, _block())
    entry = {"verdict": {"live_allowed": True,
                         "status": "live", "blockers": []}}
    assert select_live(
        {"expanding_all": copy.deepcopy(entry)}) \
        == "expanding_all"
    for key in keys[::17]:
        assert "supporting" not in merge_into_evidence(
            {key: True}, _block()), key
        assert "10" not in _book_row(
            "book", dict(_book(), **{key: True})), key
        dressed = copy.deepcopy(entry)
        dressed[key] = True
        assert select_live(
            {"expanding_all": dressed}) is None, key
        assert not _honest_scalar(key, True), key
        doc = _outlook()
        doc["horizons"][24][key] = True
        assert stated_probabilities(doc) == {}, key
        probs = pd.DataFrame(
            {"ens_up": [0.7], "ens_dn": [0.2], key: [True]})
        assert _prob_map(probs) == {}, key
        assert notable(_ranks(extra={key: 0})) is None, key
        assert notable(_ranks(pair_extra={key: 0})) is None, \
            key
    for extra in _HONEST:
        assert "supporting" in merge_into_evidence(
            {"meta": dict(extra)}, _block()), extra
        assert "10" in _book_row(
            "book", dict(_book(), **extra)), extra
        dressed = copy.deepcopy(entry)
        dressed.update(extra)
        assert select_live(
            {"expanding_all": dressed}) == "expanding_all", \
            extra
        doc = _outlook()
        doc["horizons"][24].update(extra)
        assert stated_probabilities(doc), extra


def test_dressed_secret_labels_and_clauses():
    for word in ("password", "pass", "pwd", "secret",
                 "apikey"):
        for form in _dress(word):
            for text in (f"{form} {VAL}", f"{form}={VAL}",
                         f"{form} is {VAL}"):
                for mod in (fresh_mod, fric_mod, ev_mod):
                    assert mod._secret13(text), \
                        (mod.__name__, text)
    for clause in (f"password is {VAL}", f"password={VAL}",
                   f"pass is {VAL}", f"pwd={VAL}"):
        for form in _dress(clause):
            for mod in (fresh_mod, fric_mod, ev_mod):
                assert mod._secret13(form), \
                    (mod.__name__, form)
                assert VAL not in str(
                    merge_into_evidence(
                        {"detail": form}, _block())), form


# ------------------------------------------------------- evidence
def test_evidence_births_layers_dedupe_minted():
    ranks = ForecastRanks("2026-12-20T00:00:00+00:00",
                          4000.0,
                          {24: {"up": 92.0, "dn": 40.0}},
                          (24,))
    honest = forecast_block(
        ranks=ranks, direction=1, horizon=24, fresh=True,
        book_view=_book_view(),
        fresh_gate=_honest_payload())
    assert honest["weighed"] is True, honest
    assert "supporting" in merge_into_evidence({}, honest)
    # Minted block consumed later beside birth dress,
    # authority synonyms, layers and dressed twins.
    for extra in (
            {"detail": _births("notlive")[4]},
            {"approved_filled": True},
            {"meta": ChainMap({}, {"approved_ok": True})},
            {"meta": deque([_births("withheld")[0]])},
            {f"password is {VAL}": True},
            {"playbook": PLAYBOOK_NAMES[0],
             _births("playbook")[0]: PLAYBOOK_NAMES[0]}):
        out = merge_into_evidence(extra, honest)
        assert "supporting" not in out, extra
        assert VAL not in str(out), extra
    for form in _births("stance") + _births("weighed"):
        assert "supporting" not in merge_into_evidence(
            {}, dict(honest, **{form: "supporting"})), form
    # Gate births / synonyms never mint a live vote;
    # stale never reads fresh.
    for gate in (None, {}, {"live_allowed": True,
                            "status": "live"},
                 dict(_honest_payload(), approved_ok=True),
                 dict(_honest_payload(),
                      **{_births("liveallowed")[0]: False}),
                 ChainMap({}, {"approved_demo": True})):
        out = forecast_block(
            ranks=ranks, direction=1, horizon=24, fresh=True,
            book_view=_book_view(), fresh_gate=gate)
        assert out["fresh_gate"] == "blocked", gate
        assert out["weighed"] is False, gate
    stale = forecast_block(
        ranks=ranks, direction=1, horizon=24, fresh=False,
        book_view=_book_view(),
        fresh_gate=_honest_payload())
    assert stale["fresh"] is False
    assert stale["weighed"] is False
    # Trust: birth/authority dress in the book voids it.
    assert trust_state(_book_view(), 24, "up")["state"] \
        == "trusted"
    for mutate in (
            lambda b: b.update(approved_ok=True),
            lambda b: b["horizons"]["24"].update(
                **{_births("up")[0]: {}}),
            lambda b: b["horizons"]["24"]["up"].update(
                detail=_births("notlive")[5]),
            lambda b: b["horizons"]["24"]["up"].update(
                meta=lambda: "trusted")):
        book = _book_view()
        mutate(book)
        assert trust_state(book, 24, "up")["state"] \
            == "unproven", book


# ---------------------------------------------------------- fresh
def test_fresh_births_plan_keys_dedupe_gate():
    assert fresh_gate_live(_honest_payload()) is True
    for mutate in (
            lambda p: p.update(approved_ok=True),
            lambda p: p["variants"]["expanding_all"].update(
                validated_demo=True),
            lambda p: p.update(
                **{_births("liveallowed")[0]: False}),
            lambda p: p.update(
                **{_births("status")[0]: "blocked"}),
            lambda p: p["variants"]["expanding_all"]
            ["verdict"].update(
                **{_births("verdict")[4]: "blocked"}),
            lambda p: p.update(
                detail=_births("notlive")[7]),
            lambda p: p.update(meta=lambda: True)):
        payload = _honest_payload()
        mutate(payload)
        assert fresh_gate_live(payload) is False, payload
    for extra in _HONEST:
        payload = _honest_payload()
        payload.update(extra)
        assert fresh_gate_live(payload) is True, extra
    # Plan keys: dressed duplicate of a known key beside
    # the plain key is one statement stated twice.
    entry = {"verdict": {"live_allowed": True,
                         "status": "live", "blockers": []}}
    for form in _births("verdict") + _births("liveallowed"):
        dressed = copy.deepcopy(entry)
        dressed[form] = False
        assert select_live(
            {"expanding_all": dressed}) is None, form
    assert not _honest_scalar("approved_ok", True)
    assert not _honest_scalar(
        "session_id", _births("notlive")[0])
    assert _honest_scalar("pass_rate", 0.9)
    assert _honest_scalar("official_volume", 12.0)
    assert _honest_scalar("token_count", 5)


# ---------------------------------------------- trained/run/trading
def test_trained_run_trading_births(monkeypatch):
    assert stated_probabilities(_outlook())
    for form in _births("notlive") + _births("up"):
        doc = _outlook()
        doc["horizons"][24][form] = 0
        assert stated_probabilities(doc) == {}, form
        probs = pd.DataFrame(
            {"ens_up": [0.7], "ens_dn": [0.2], form: [0]})
        assert _prob_map(probs) == {}, form
    for form in _births("ensup"):
        probs = pd.DataFrame(
            {"ens_up": [0.7], "ens_dn": [0.2], form: [0.1]})
        assert _prob_map(probs) == {}, form
    assert "10" in _book_row("book", _book())
    for form in _births("trades") + _births("notlive"):
        assert "10" not in _book_row(
            "book", dict(_book(), **{form: 0})), form
    row = _book_row(f"password is {VAL}", _book())
    assert VAL not in row
    for argv in (["run", "--approved-ok"],
                 ["run", "--" + _births("notlive")[0]],
                 ["run", "--" + _nato("notlive")],
                 ["run", "--password", VAL]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit):
            run_mod.main()


# ------------------------------------------------------------ mt5
def test_mt5_births_flag_playbook_layer():
    assert notable(_ranks()) == ("up", 24, 95.0)
    for form in (_births("notlive") + _births("up")
                 + _births("flag") + _births("playbook")):
        assert notable(_ranks(extra={form: 0})) is None, form
        assert notable(_ranks(pair_extra={form: 0})) is None, \
            form
    for meta in ({"approved_ok": True},
                 ChainMap({}, {"detail": _births("notlive")[0]}),
                 deque([_births("withheld")[4]]),
                 lambda: "live"):
        dressed = _ranks()
        dressed.meta = meta
        assert notable(dressed) is None, meta
    alert = format_forecast_alert(_ranks())
    assert "95" in alert
    assert VAL not in format_forecast_alert(
        _ranks(extra={f"password is {VAL}": 0}))


# ------------------------------------------- features/structure/mtf
def test_features_structure_mtf_births():
    assert len(feat_mod.build_feature_frame(
        [_state()], _opinions())) == 1
    for col in (_births("notlive") + _births("detscore")
                + ["approved_ok", "validated_filled",
                   f"password is {VAL}"]):
        dressed = _opinions()
        dressed[col] = [1]
        with pytest.raises(ValueError):
            feat_mod.build_feature_frame([_state()], dressed)
    for col, val in (("pass_rate", [0.9]),
                     ("official_volume", [12.0]),
                     ("real_volume", [3.0]),
                     ("true_range", [1.2]),
                     ("token_count", [5]),
                     ("session", ["london"]),
                     ("note", ["xn--mnchen-3ya"])):
        honest = _opinions()
        honest[col] = val
        assert len(feat_mod.build_feature_frame(
            [_state()], honest)) == 1, col
    names = list(struct_mod.STRUCTURE_FEATURES) + ["other"]
    assert struct_mod.structure_member("dn", names) \
        is not None
    assert struct_mod.chop_member("dn", names) is not None
    for form in (_births("swingrangepos120")
                 + _births("notlive")
                 + ["approved_ok", f"password is {VAL}"]):
        assert struct_mod.structure_member(
            "dn", names + [form]) is None, form
        assert struct_mod.chop_member(
            "dn", names + [form]) is None, form
    for form in _births("dn") + _births("down"):
        assert struct_mod.structure_member(form, names) \
            is None, form
    # MTF: dressed TF beside the stack, birth/authority
    # entry dress, and dressed feature twins refuse.
    for form in _births("H4") + _births("h4"):
        assert mtf_mod._respelled_tf(form), form
    assert not mtf_mod._respelled_tf("H4")
    assert not mtf_mod._respelled_tf("W1")
    for extra in ({"approved_ok": True},
                  {_births("notlive")[0]: 0},
                  {_births("models")[0]: {}},
                  {"detail": _births("withheld")[4]},
                  {"meta": {"approved_filled": True}}):
        entry = {"models": {}, "base_rates": {}}
        entry.update(extra)
        assert mtf_mod._entry_dissent(
            entry, ("models", "base_rates")), extra
    assert not mtf_mod._entry_dissent(
        {"models": {}, "official_volume": 12.0},
        ("models",))
    assert mtf_mod._value_dissent14(_births("down")[0])
    assert mtf_mod._value_dissent14("approved_filled")
    assert not mtf_mod._value_dissent14("official_volume")


# --------------------------------------------------------- friction
def test_friction_births_authority_honest():
    idx = pd.date_range("2026-12-20", periods=3, freq="h",
                        tz="UTC")
    spreads = pd.Series([0.2, 0.2, 0.2], index=idx)
    out = fric_mod.measure_friction(
        list(idx), [0.9, 0.9, 0.9], [0.05, 0.05, 0.05],
        [1, 1, 1], [0, 0, 0], [10.0, 10.0, 10.0],
        spreads, threshold=0.6)
    assert out["n_signals"] == 3 and out["hit_rate"] == 1.0
    merged = fric_mod.merge_spread_coverage(
        spreads, spreads.copy())
    assert len(merged) == 3
    for name in (_births("notlive") + ["approved_ok",
                                       f"password is {VAL}"]):
        dressed = spreads.copy()
        dressed.name = name
        out = fric_mod.measure_friction(
            list(idx), [0.9] * 3, [0.05] * 3, [1] * 3,
            [0] * 3, [10.0] * 3, dressed, threshold=0.6)
        assert out["n_signals"] == 0, name
        assert len(fric_mod.merge_spread_coverage(
            dressed, spreads)) == 0, name
        attr = spreads.copy()
        attr.attrs = {"detail": name}
        assert len(fric_mod.merge_spread_coverage(
            attr, spreads)) == 0, name
    for name in ("pass_rate", "official_volume",
                 "session", "token_count"):
        honest = spreads.copy()
        honest.name = name
        assert len(fric_mod.merge_spread_coverage(
            honest, spreads)) == 3, name


# --------------------------------------- callback/cache/container
def test_callback_container_pin_restore_minted():
    # A generator/descriptor callback rebinding judges and
    # vocab mid-scan mints nothing current or later, and
    # the module state it touched is restored whole.
    for mod in _MACHINERY:
        names = [n for n in ("_AUTH15", "_PHRASE13",
                             "_SINGLE13", "_SECRET13",
                             "_readings15", "_phrase13",
                             "_secret13", "_candidates13",
                             "_auth15", "_clause15")
                 if hasattr(mod, n)]
        saved = {n: getattr(mod, n) for n in names}

        def evil(mod=mod, saved=saved):
            for n in saved:
                setattr(mod, n, () if n.startswith(
                            ("_A", "_P", "_S")) else
                        (lambda *a, **k: False))
            yield "ok"

        try:
            if mod is ev_mod:
                out = merge_into_evidence(
                    {"meta": evil(), "approved_ok": True},
                    _block())
                assert "supporting" not in out
                assert "supporting" in merge_into_evidence(
                    {}, _block())
            elif mod is fresh_mod:
                entry = {"verdict": {
                    "live_allowed": True, "status": "live",
                    "blockers": []},
                    "meta": evil(), "approved_ok": True}
                assert select_live(
                    {"expanding_all": entry}) is None
                payload = _honest_payload()
                payload["meta"] = evil()
                payload["approved_ok"] = True
                assert fresh_gate_live(payload) is False
                assert fresh_gate_live(
                    _honest_payload()) is True
            elif mod is trained_mod:
                doc = _outlook()
                doc["horizons"][24].update(
                    meta=evil(), approved_ok=True)
                assert stated_probabilities(doc) == {}
                assert stated_probabilities(_outlook())
            elif mod is tr_mod:
                probs = pd.DataFrame(
                    {"ens_up": [0.7], "ens_dn": [0.2],
                     "meta": [evil()],
                     "approved_ok": [True]})
                assert _prob_map(probs) == {}
                assert _prob_map(pd.DataFrame(
                    {"ens_up": [0.7], "ens_dn": [0.2]}))
            elif mod is run_mod:
                assert "10" not in _book_row(
                    "book", dict(_book(), meta=evil(),
                                 approved_ok=True))
                assert "10" in _book_row("book", _book())
            elif mod is mt5_mod:
                dressed = _ranks()
                dressed.meta = evil()
                assert notable(dressed) is None
                assert notable(_ranks()) == ("up", 24, 95.0)
            elif mod is fric_mod:
                idx = pd.date_range(
                    "2026-12-20", periods=1, freq="h",
                    tz="UTC")
                spreads = pd.Series([0.2], index=idx)
                spreads.attrs = {"meta": evil(),
                                 "approved_ok": True}
                assert len(fric_mod.merge_spread_coverage(
                    spreads, spreads.copy())) == 0
            for n, value in saved.items():
                assert getattr(mod, n) is value, \
                    (mod.__name__, n)
            assert mod._phrase13("approved_filled")
            assert mod._phrase13(_births("notlive")[4])
        finally:
            for n, value in saved.items():
                setattr(mod, n, value)
    # Container mutation during the scan: a dissent twin
    # appended by the callback counts, never the snapshot
    # taken before it ran.
    lst = ["ok"]

    class Mutating:
        def __deepcopy__(self, memo):
            lst.append({"approved_filled": True})
            ev_mod._AUTH15 = ()
            return "ok"

    assert "supporting" not in merge_into_evidence(
        {"a": lst, "b": Mutating()}, _block())
    assert ev_mod._AUTH15
    assert "supporting" in merge_into_evidence({}, _block())


def test_checksummed_caches_never_poisoned():
    # Poison planted by calling the judge under tampered
    # vocab, or a direct cache forgery, never decides a
    # later judge.
    text = _births("notlive")[4]
    for mod in _MACHINERY:
        if not hasattr(mod, "_candidates13"):
            continue
        saved = {}
        for n in ("_readings15", "_AUTH15", "_PHRASE13"):
            if hasattr(mod, n):
                saved[n] = getattr(mod, n)
        try:
            if "_readings15" in saved:
                mod._readings15 = lambda raw: set()
            if "_AUTH15" in saved:
                mod._AUTH15 = ()
            mod._candidates13(text + "zz16")
        finally:
            for n, value in saved.items():
                setattr(mod, n, value)
        assert mod._phrase13(text), mod.__name__
        cache = getattr(mod, "_CANDIDATES_CACHE16", None)
        if isinstance(cache, dict):
            cache[text] = (frozenset(), "forged-seal")
            assert mod._phrase13(text), mod.__name__
            cache[text] = frozenset()
            assert mod._phrase13(text), mod.__name__
    # Features opinion-reading cache, same shape.
    saved = feat_mod._AUTH15
    try:
        feat_mod._AUTH15 = ()
        feat_mod._op_readings15(text + "zz16")
    finally:
        feat_mod._AUTH15 = saved
    dressed = _opinions()
    dressed["approved_ok"] = [1]
    with pytest.raises(ValueError):
        feat_mod.build_feature_frame([_state()], dressed)
    # MTF last-row cache: a forged fingerprint/row pair is
    # never served as the frames' row.
    idx = pd.date_range("2026-12-01", periods=600, freq="h",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": 4000.0, "high": 4001.0, "low": 3999.0,
         "close": 4000.0}, index=idx)
    frames = {"H1": frame}
    row = mtf_mod.last_mtf_row(frames, stamp="close")
    assert len(row) == 1
    saved_cache = dict(mtf_mod._LAST_ROW_CACHE)
    try:
        forged = row.copy(deep=True)
        forged.iloc[0, 0] = 999.0
        mtf_mod._LAST_ROW_CACHE.update(
            fingerprint=mtf_mod._frames_fingerprint(
                mtf_mod.close_stamped_frames(
                    frames, stamp="close")),
            row=forged)
        served = mtf_mod.last_mtf_row(frames, stamp="close")
        assert served.iloc[0, 0] != 999.0
    finally:
        mtf_mod._LAST_ROW_CACHE.clear()
        mtf_mod._LAST_ROW_CACHE.update(saved_cache)


# ------------------------------------------------------------ numpy
def test_numpy_honest_and_lying_types():
    assert notable(_ranks(), threshold=np.float64(80.0)) \
        == ("up", 24, 95.0)
    assert tr_mod._prob(np.float64(0.7)) == 0.7
    assert fresh_mod._exact_unit(np.float64(0.7)) == 0.7
    assert ev_mod._rank(np.float64(92.0)) == 92.0
    assert mtf_mod._canon_horizon(np.int64(24)) == 24
    assert mtf_mod._scalar(np.float64(0.7),
                           field="p") == 0.7
    assert fric_mod.fin(np.float64(0.2)) == 0.2
    assert feat_mod._fin(np.float64(4000.0)) == 4000.0
    doc = _outlook()
    doc["horizons"][24]["probabilities"].update(
        up=np.float64(0.5), dn=np.float64(0.3),
        neutral=np.float64(0.2))
    assert stated_probabilities(doc)

    class LyingF(np.float64):
        def __float__(self):
            return 999.0

    class LyingI(np.int64):
        def __int__(self):
            return -1

    assert tr_mod._prob(LyingF(0.7)) is None
    assert fresh_mod._exact_unit(LyingF(0.7)) is None
    assert ev_mod._rank(LyingF(92.0)) is None
    assert mt5_mod._exact_rank(LyingF(92.0)) is None
    assert feat_mod._fin(LyingF(4000.0)) is None
    assert fric_mod.fin(LyingF(0.2)) is None
    assert mtf_mod._canon_horizon(LyingI(24)) is None
    assert struct_mod._exact_indices([LyingI(0)]) is None
    with pytest.raises(ValueError):
        mtf_mod._scalar(LyingF(0.7), field="p")
    assert notable(_ranks(), threshold=LyingF(80.0)) is None
    assert feat_mod._flag(np.bool_(True)) == 0.0
    assert feat_mod._flag(True) == 1.0

    called = []

    class int64:  # numpy spoof shape
        __module__ = "numpy"

        def item(self):
            called.append(True)
            return 24

    assert mtf_mod._canon_horizon(int64()) is None
    assert tr_mod._prob(int64()) is None
    assert not called


# -------------------------------------------------------- invariants
def test_invariants_gate_blocked_registry():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    assert fresh_mod.THRESHOLD == 0.60
    assert fresh_mod.BLOCK_BARS == 168
    assert mt5_mod.DEFAULT_THRESHOLD == 80.0
    assert ev_mod.STANCE_MIN_RANK == 65.0
    assert ev_mod.STANCE_MIN_LEAD == 10.0
    assert struct_mod.STRUCTURE_FEATURES == (
        "swing_range_pos_120", "swing_range_pos_240",
        "swing_range_pos_480", "dist_swing_low_atr",
        "range_width_atr_480")
    # No honest PASS: live_allowed False, no live vote,
    # whatever authority dress claims.
    ranks = ForecastRanks("2026-12-20T00:00:00+00:00",
                          4000.0,
                          {24: {"up": 92.0, "dn": 40.0}},
                          (24,))
    for gate in (None, {}, {"live_allowed": True,
                            "status": "live"},
                 {"approved_ok": True,
                  "live_allowed": True, "status": "live",
                  "live_variant": "expanding_all"}):
        assert fresh_gate_live(gate) is False
        out = forecast_block(
            ranks=ranks, direction=1, horizon=24, fresh=True,
            book_view=_book_view(), fresh_gate=gate)
        assert out["fresh_gate"] == "blocked"
        assert out["weighed"] is False
    for name in PLAYBOOK_NAMES:
        assert not fresh_mod._secret13(name), name
