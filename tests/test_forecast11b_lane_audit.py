"""Forecast round11 slice B: NEW degenerate shapes beyond round10.

Secret dress in synonym/leet/compound/URL-userinfo/PEM form and
plural/compound TAKE dress on cards and stored records; horizon
vocabulary in word-number/decimal/scientific/hex/fullwidth/
Arabic-digit/reversed/week form silently dropping the dissenting
clock, plus a contradictory synonym rank twin beside the canonical
pair; timeframe aliases (leading-zero, minutes-as-M, compound-
embedded, bare minutes, H24) silently dropping a forecast TF while
honest extra stack TFs stay; a foreign-scale splice in the MIDDLE
of the tape (round10 caught only the tail) minting labels, forward
outcomes, structure and MTF features; longdouble hair past the
rank/probability bound rounding back inside it. Fail-closed; the
forecast live gate stays blocked.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import api as A
from goldenswing.forecast import horizons as H
from goldenswing.forecast import labels as L
from goldenswing.forecast import mtf as M
from goldenswing.forecast import outlook as O
from goldenswing.forecast import structure as S

_SEC = "hunter" + "2secret99"


def _frame(n=400, base=4000.0, freq="h"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq)
    close = np.full(n, base)
    return pd.DataFrame(
        {"open": close, "high": close + 10.0,
         "low": close - 10.0, "close": close}, index=idx)


def _splice(frame, a=150, b=200, v=1.08):
    out = frame.copy()
    for col, off in (("open", 0.0), ("close", 0.0),
                     ("high", 0.01), ("low", -0.01)):
        out.iloc[a:b, out.columns.get_loc(col)] = v + off
    return out


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} {i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0, "ret_pct": 1.0,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _ho(**over):
    kw = {"horizon": 24, "up_rank": 95.0, "dn_rank": 5.0,
          "close": 4000.0, "atr": 10.0,
          "samples": [_sample(i) for i in range(30)],
          "h1": None, "disagreement": 0.1}
    kw.update(over)
    return O.horizon_outlook(**kw)


def _blk(ranks):
    return O.build_outlook(
        ranks=ranks, close=4000.0, atr=10.0,
        samples=[_sample(i) for i in range(30)], h1=None)


# ── secret / TAKE dress: synonym, leet, compound, encoded ─────

def test_secret_synonym_leet_compound_url_pem_card():
    for txt in (f"pass-word: {_SEC}", f"pass word is {_SEC}",
                f"p@ssword={_SEC}", f"passw0rd={_SEC}",
                f"s3cret={_SEC}", f"t0ken={_SEC}",
                f"credentials: {_SEC}", f"otp is {_SEC}",
                f"pin is {_SEC}", f"auth={_SEC}",
                f"jwt={_SEC}", f"refresh_token={_SEC}",
                f"client_secret={_SEC}", f"x-api-key: {_SEC}",
                f"seed phrase {_SEC}", f"mnemonic: {_SEC}",
                f"recovery code {_SEC}", f"2fa code {_SEC}",
                f"verification code {_SEC}",
                f"https://user:{_SEC}@example.com/x",
                f"-----BEGIN PRIVATE KEY----- {_SEC}"):
        line = O.horizon_line(
            "1d", dict(_ho(), scenario=txt), close=4000.0)
        assert _SEC not in line, txt
    # Honest scenario text still renders.
    line = O.horizon_line(
        "1d", dict(_ho(), scenario="pin bar at resistance"),
        close=4000.0)
    assert "resistance" in line


def test_secret_synonym_stamp_not_stored():
    blk = O.build_outlook(
        ranks={"24": {"up": 95, "dn": 5}}, close=4000.0,
        atr=10.0, samples=[_sample(i) for i in range(30)],
        h1=None, model_version=f"credentials-{_SEC}",
        feature_set=f"otp-{_SEC}")
    assert _SEC not in repr(blk)


def test_take_plural_compound_dress_not_rendered():
    for txt in ("take longs", "take a long", "take the short",
                "longs now", "shorts now", "buying now",
                "selling now", "short it", "long it",
                "market buy", "market sell", "enter a long",
                "open a short", "place a long order"):
        line = O.horizon_line(
            "1d", dict(_ho(), scenario=txt), close=4000.0)
        tail = line.lower()
        assert txt not in tail, txt


# ── horizon vocabulary: word/encoded/reversed clocks ──────────

def test_respelled_horizon_word_encoded_reversed_visible():
    for key, h in (("three days", "72"), ("seventy-two", "72"),
                   ("72.0", "72"), ("72e0", "72"), ("+72", "72"),
                   (" 72", "72"), ("72 ", "72"), ("0x48", "72"),
                   ("７２", "72"), ("٧٢", "72"), ("d3", "72"),
                   ("day3", "72"), ("1w", "168"), ("w1", "168"),
                   ("wk", "168"), ("one week", "168"),
                   ("fifteen days", "360")):
        blk = _blk({"24": {"up": 95, "dn": 5},
                    key: {"up": 5, "dn": 95}})
        assert blk["horizons"][h]["direction"] is None, key
    # A reversed twin beside the canonical clock contradicts it.
    blk = _blk({"24": {"up": 95, "dn": 5},
                "d1": {"up": 5, "dn": 95}})
    assert blk["horizons"]["24"]["direction"] is None
    assert _blk({"24": {"up": 95, "dn": 5}}
                )["horizons"]["24"]["direction"] == "UP"


def test_inner_rank_synonym_twin_contradicts_pair():
    for inner in ({"up": 95, "dn": 5, "down": 99},
                  {"up": 95, "dn": 5, "UP": 1},
                  {"up": 95, "dn": 5, "long": 1},
                  {"up": 95, "dn": 5, "up_rank": 1}):
        blk = _blk({"24": inner})
        assert blk["horizons"]["24"]["direction"] is None, inner


# ── timeframe aliases silently dropping a forecast TF ─────────

def test_tf_alias_leading_zero_minutes_compound_refused():
    for key in ("H04", "H01", "M05", "M015", "D01", "M60",
                "M240", "M1440", "H24", "H1h", "H4h", "gold_h4",
                "frames_h4", "xau_h4", "H4x", "xH4", "HH4",
                "60", "240", "1440"):
        with pytest.raises(ValueError):
            M.build_mtf_frame(
                {"H1": _frame(), key: _frame(100, freq="4h")},
                stamp="close")
    # Honest extra stack TFs are not forecast inputs and stay
    # skipped, never refused (MN1 shape, round6).
    for key in ("W1", "M30", "M1", "H2", "H12", "MN1"):
        assert len(M.build_mtf_frame(
            {"H1": _frame(), key: _frame(100, freq="4h")},
            stamp="close")) > 0, key
    assert len(M.build_mtf_frame(
        {"H1": _frame(), "H4": _frame(100, freq="4h")},
        stamp="close")) > 0


# ── foreign splice in the middle of the tape ──────────────────

def test_foreign_splice_middle_no_labels_outcomes():
    f = _splice(_frame())
    lab = L.build_labels(f, np.full(400, 10.0), horizon=24)
    assert lab["y_up"].sum() == 0.0
    assert lab["y_dn"].sum() == 0.0
    # Windows crossing/entirely inside the splice are unknown,
    # never a fabricated -99% outcome; honest windows remain.
    out = O.forward_outcomes(f, 24)
    assert len(out["ret_pct"]) > 0
    assert out["ret_pct"].min() > -50.0
    assert out["ret_pct"].max() < 50.0
    honest = O.forward_outcomes(_frame(), 24)
    assert len(honest["ret_pct"]) > len(out["ret_pct"])
    lab_h = L.build_labels(_frame(), np.full(400, 10.0),
                           horizon=24)
    assert lab_h["y_up"].notna().sum() > \
        lab["y_up"].notna().sum()


def test_foreign_splice_middle_no_structure_mtf():
    with pytest.raises(ValueError):
        S.build_structure_features(_splice(_frame()))
    with pytest.raises(ValueError):
        M.build_mtf_frame(
            {"H1": _frame(),
             "H4": _splice(_frame(100, freq="4h"), 40, 60)},
            stamp="close")
    with pytest.raises(ValueError):
        M.build_mtf_frame(
            {"H1": _splice(_frame())}, stamp="close")
    assert len(S.build_structure_features(_frame())) == 400


# ── longdouble hair past the bound ────────────────────────────

def test_longdouble_hair_past_rank_prob_bound_absent():
    if np.finfo(np.longdouble).nmant <= 52:
        pytest.skip("longdouble is float64 here")
    over_rank = np.longdouble(100) + np.longdouble("1e-16")
    assert O._rank100(over_rank) is None
    assert O._rank100(np.longdouble(95)) == 95.0
    probs = {"state": "calibrated", "n": 100,
             "up": np.longdouble(1) + np.longdouble("1e-18"),
             "dn": 0.0, "neutral": 0.0,
             "large_up": None, "large_dn": None}
    assert not O._probs_ok(probs)
    with pytest.raises(ValueError):
        A.HorizonScores(
            24, "1d",
            np.array([0.5, 1.0], dtype=np.longdouble)
            + np.array([0, np.longdouble("1e-18")],
                       dtype=np.longdouble),
            np.array([0.5, 0.5]), np.array([50.0, 60.0]),
            np.array([50.0, 50.0]))
    # Agreement threshold hair past 1 is not a threshold.
    pf = pd.DataFrame({"ens_up": [0.9], "ens_dn": [0.1]},
                      index=[0])
    assert H.agreement_directions(
        {24: pf, 72: pf.copy(), 168: pf.copy()},
        threshold=np.longdouble(1)
        + np.longdouble("1e-18")) == {}


# ── composed rehearsal ─────────────────────────────────────────

def test_composed_hostile_no_take_live_secret_honest_renders():
    blk = _blk({"24": {"up": 95, "dn": 5},
                "three days": {"up": 5, "dn": 95}})
    card = O.render_card(
        close=4000.0, bar_time="2026-01-01", outlook=blk,
        ranks={"24": {"up": 95, "dn": 5}})
    assert "UP →" in card  # honest gold outlook still renders
    assert blk["horizons"]["72"]["direction"] is None
    line = O.horizon_line(
        "1d", dict(_ho(),
                   scenario=f"take longs pass-word: {_SEC}"),
        close=4000.0)
    assert _SEC not in line and "take longs" not in line
    assert "LIVE" not in card
    with pytest.raises(ValueError):
        M.build_mtf_frame(
            {"H1": _frame(), "M240": _frame(100, freq="4h")},
            stamp="close")
    assert _ho()["direction"] == "UP"
