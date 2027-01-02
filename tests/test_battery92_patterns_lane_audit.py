"""Battery92 chart_patterns_mtf perf slice.

batch08 stalls in test_gs_audit_p0::
test_acceptance_still_passes_on_second_run_same_journal —
acceptance cycle -> mt5_runner._run_earners/_run_earner ->
registered_earners.candidates/_triggers:1225 ->
chart_patterns_mtf.earner_triggers_mtf:591 /
pattern_trades_mtf:369 (ABRT in batch08.log).

Measured pre-fix (1600-bar scan, threaded bias frames):
pattern_trades_mtf ~400-520ms per earner; the 14 MTF earners
share only 4 distinct (scan, tf, bias) contents (M5x4, M15x5,
H1x4, H4x1) yet every earner recomputes ALL pattern families
— 7.9s for one earner pass.  Inside one call, bias_series
spends ~224ms of the M5 call building an object array of
47924 Timestamps ((bias time + Timedelta).to_numpy()) only to
searchsorted it; the per-bar loop re-derives identical neckline
aggregates and harmonic confirmation reads on every bar until
the next swing confirms.

The fix must keep every verdict exact: the equivalence corpus
below pins pattern_trades_mtf + bias_series digests captured
pre-fix across walk/trend/down/range/jump/flat shapes on
M5/M15/H1/H4; a mutated frame re-judges (content key, never
identity); caller mutation of a returned dict never poisons
the shared store; unsound aux columns still refuse even with
a warm cache; junk shapes judge identically.
"""
import hashlib

import numpy as np
import pandas as pd
import pytest

from goldenswing.playbooks import chart_patterns_mtf as CPM

_FREQ = {"M5": "5min", "M15": "15min", "H1": "1h", "H4": "4h",
         "D1": "1D"}
_BIAS = {"M5": "M15", "M15": "H1", "H1": "H4", "H4": "D1"}
_KINDS = ("walk", "trend", "down", "range", "jump", "flat")


def _frame(close, freq, tz="UTC"):
    close = np.asarray(close, float)
    n = len(close)
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    return pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n, freq=freq,
                              tz=tz),
        "open": open_,
        "high": np.maximum(open_, close) + 0.4,
        "low": np.minimum(open_, close) - 0.4,
        "close": close, "volume": np.ones(n)})


def _corpus(kind, seed, n=1600):
    rng = np.random.default_rng(seed)
    if kind == "walk":
        return 4000 + np.cumsum(rng.normal(0, 1.5, n))
    if kind == "trend":
        return 4000 + np.cumsum(rng.normal(0.08, 1.0, n))
    if kind == "down":
        return 4500 + np.cumsum(rng.normal(-0.08, 1.0, n))
    if kind == "range":
        return 4000 + 18 * np.sin(np.arange(n) / 23.0) \
            + rng.normal(0, 0.7, n)
    if kind == "jump":
        close = 4000 + np.cumsum(rng.normal(0, 1.2, n))
        close[700:] += 25
        close[1100:] -= 40
        return close
    return 4000 + rng.normal(0, 0.05, n)


def _pair(kind, tf):
    seed = 1000 * _KINDS.index(kind) + list(_FREQ).index(tf)
    df = _frame(_corpus(kind, seed), _FREQ[tf])
    bias = _frame(_corpus(kind, seed + 500, 900), _FREQ[_BIAS[tf]])
    return df, bias


def _digest(trades):
    return hashlib.sha256(
        repr(sorted((k, tuple(v)) for k, v in trades.items()))
        .encode()).hexdigest()[:16]


def _bias_digest(values):
    return hashlib.sha256(
        np.nan_to_num(values, nan=9.0).tobytes()).hexdigest()[:16]


# Digests captured pre-fix (battery92 patterns lane): every
# (bar, dir, stop, tag) of every variant, and the bias vote
# per bar, must survive the perf fix bit-exact.
_EXPECTED = {
    ("walk", "M5"): ("004008f874501d5b", "88b344a756b64bd3", 259),
    ("walk", "M15"): ("abe97b27a81f84ee", "6b9a727b77019d9c", 213),
    ("walk", "H1"): ("775b230b4f47b1db", "34c2c9563075d192", 279),
    ("walk", "H4"): ("9b7e38359e0eda50", "c49b6625f915502f", 195),
    ("trend", "M5"): ("7dc8dc93ac76a24d", "c894d268f4743e01", 295),
    ("trend", "M15"): ("558432bb893a6f15", "7327f24bf222a188", 256),
    ("trend", "H1"): ("80251073c4fdb81e", "8749f89493a88225", 248),
    ("trend", "H4"): ("149713f742ff024a", "ecf18a386754f898", 281),
    ("down", "M5"): ("a113773ae9c9d404", "3be96ae093986ce5", 267),
    ("down", "M15"): ("4436f96a447252ef", "0ff34c1292914455", 266),
    ("down", "H1"): ("af5c729149900cbf", "7385cc48f5954fb8", 268),
    ("down", "H4"): ("29d56156922066af", "292864a130fa9359", 206),
    ("range", "M5"): ("05b461239f0e3fe5", "0741c4860d39402d", 86),
    ("range", "M15"): ("02662cbb1911d218", "ac7812df2de44166", 79),
    ("range", "H1"): ("ca0b9f0fe06bdf33", "c78faa59f63cad39", 67),
    ("range", "H4"): ("079834e0d269ab1c", "fd5c6aa52bde2b54", 86),
    ("jump", "M5"): ("c3cdb9aff47ec6f9", "de2c9656981b146a", 281),
    ("jump", "M15"): ("505d3bc126560193", "7e6af0df7e65885f", 259),
    ("jump", "H1"): ("e1411387c49305b7", "7150e80d055cac95", 257),
    ("jump", "H4"): ("a38746e01c703e1a", "ecf18a386754f898", 220),
    ("flat", "M5"): ("4f53cda18c2baa0c", "31a5bfdeb6c746ed", 0),
    ("flat", "M15"): ("4f53cda18c2baa0c", "7b471d5234a34533", 0),
    ("flat", "H1"): ("4f53cda18c2baa0c", "08ea490a4618e5d1", 0),
    ("flat", "H4"): ("4f53cda18c2baa0c", "326f17097ecc6fe1", 0),
}


@pytest.mark.parametrize("kind", _KINDS)
@pytest.mark.parametrize("tf", ("M5", "M15", "H1", "H4"))
def test_pattern_equivalence_corpus(kind, tf):
    df, bias = _pair(kind, tf)
    trades = CPM.pattern_trades_mtf(df, tf, bias)
    want_digest, want_bias, want_count = _EXPECTED[(kind, tf)]
    assert _digest(trades) == want_digest
    assert sum(len(v) for v in trades.values()) == want_count
    assert _bias_digest(CPM.bias_series(df, tf, bias)) == want_bias


# -- repetition: one compute per distinct content -------------

def _count_swings(monkeypatch):
    calls = []
    real = CPM.swings

    def counting(high, low, w=3):
        calls.append(1)
        return real(high, low, w=w)

    monkeypatch.setattr(CPM, "swings", counting)
    return calls


def test_same_content_fresh_copies_compute_once(monkeypatch):
    df, bias = _pair("walk", "M15")
    calls = _count_swings(monkeypatch)
    first = CPM.pattern_trades_mtf(df.copy(), "M15", bias.copy())
    second = CPM.pattern_trades_mtf(df.copy(), "M15", bias.copy())
    assert first == second and first
    assert len(calls) == 1, (
        f"identical content recomputed {len(calls)} times")


def test_all_mtf_earners_share_one_compute_per_tf(monkeypatch):
    frames = {}
    for tf in ("M5", "M15", "H1", "H4", "D1"):
        frames[tf] = _frame(
            _corpus("walk", 77 + list(_FREQ).index(tf), 1600),
            _FREQ[tf])
    calls = _count_swings(monkeypatch)
    total = 0
    for name, tf in CPM.EARNERS_MTF:
        pairs = CPM.earner_triggers_mtf(
            name, tf, frames[tf].copy(), frames[_BIAS[tf]].copy())
        total += len(pairs)
    assert total > 0
    assert len(calls) == 4, (
        f"14 earners over 4 distinct contents computed "
        f"{len(calls)} times")


def test_mutated_frame_rejudges(monkeypatch):
    df, bias = _pair("trend", "M15")
    calls = _count_swings(monkeypatch)
    CPM.pattern_trades_mtf(df.copy(), "M15", bias.copy())
    mutated = df.copy()
    mutated.iloc[900, mutated.columns.get_loc("close")] += 30.0
    mutated.iloc[900, mutated.columns.get_loc("high")] += 30.0
    out = CPM.pattern_trades_mtf(mutated, "M15", bias.copy())
    assert len(calls) == 2, "mutated content served from cache"
    again = CPM.pattern_trades_mtf(mutated.copy(), "M15",
                                   bias.copy())
    assert out == again
    assert len(calls) == 2


def test_returned_mutation_never_poisons_store():
    df, bias = _pair("range", "H1")
    first = CPM.pattern_trades_mtf(df.copy(), "H1", bias.copy())
    snapshot = {k: list(v) for k, v in first.items()}
    for rows in first.values():
        rows.append((0, 1, 1.0, "poison"))
    first["poison_variant"] = [(0, 1, 1.0, "poison")]
    second = CPM.pattern_trades_mtf(df.copy(), "H1", bias.copy())
    assert second == snapshot


def test_aux_verdicts_exact_with_warm_cache(monkeypatch):
    df, bias = _pair("walk", "H1")
    calls = _count_swings(monkeypatch)
    warm = CPM.pattern_trades_mtf(df.copy(), "H1", bias.copy())
    assert warm
    # Sound aux revision: same bars, same trades, no recompute.
    revised = df.copy()
    revised["volume"] = np.full(len(df), 3.0)
    assert CPM.pattern_trades_mtf(revised, "H1",
                                  bias.copy()) == warm
    assert len(calls) == 1
    # Unsound aux (negative volume): refused despite warm cache.
    unsound = df.copy()
    unsound.iloc[10, unsound.columns.get_loc("volume")] = -1.0
    assert CPM.pattern_trades_mtf(unsound, "H1",
                                  bias.copy()) == {}


# -- junk verdicts stay exact ----------------------------------

def test_junk_shapes_refused():
    df, bias = _pair("walk", "M15")
    assert CPM.pattern_trades_mtf(df, "M5", bias) == {}
    assert CPM.pattern_trades_mtf(df, "bogus", bias) == {}
    assert CPM.pattern_trades_mtf(None, "M15", bias) == {}
    assert CPM.pattern_trades_mtf(df, "M15", None) == {}
    nan_df = df.copy()
    nan_df.iloc[50, nan_df.columns.get_loc("close")] = np.nan
    assert CPM.pattern_trades_mtf(nan_df, "M15", bias) == {}
    respelled = df.copy()
    respelled["Close"] = respelled["close"]
    assert CPM.pattern_trades_mtf(respelled, "M15", bias) == {}
    assert CPM.earner_triggers_mtf("nope", "M15", df, bias) == []
    assert CPM.earner_triggers_mtf(
        "double_top", "M15", None, bias) == []


def test_bias_series_matches_reference_formula():
    # Reference: the pre-fix asof construction (bias bar known
    # at its close, stale beyond DUR + 96h reads NaN).
    from goldenswing.playbooks.market_maker import DUR
    from goldenswing.playbooks.owner_method import direction_series
    for tz in ("UTC", None):
        df = _frame(_corpus("trend", 31, 700), "15min", tz=tz)
        bias = _frame(_corpus("trend", 32, 400), "1h", tz=tz)
        values = direction_series(bias).astype(float)
        end = (bias["time"]
               + pd.Timedelta(minutes=DUR["H1"])).to_numpy()
        query = (df["time"]
                 + pd.Timedelta(minutes=DUR["M15"])).to_numpy()
        idx = np.searchsorted(end, query, side="right") - 1
        want = np.full(len(df), np.nan)
        age = (pd.DatetimeIndex(query).asi8
               - pd.DatetimeIndex(end).asi8[np.maximum(idx, 0)]) \
            / 60e9
        ok = (idx >= 0) & (age <= DUR["H1"] + 96 * 60)
        want[ok] = values[idx[ok]]
        got = CPM.bias_series(df, "M15", bias)
        assert np.array_equal(np.nan_to_num(got, nan=9.0),
                              np.nan_to_num(want, nan=9.0))
    # Stale bias (ends weeks before the scan): no vote.
    df = _frame(_corpus("walk", 41, 400), "15min")
    stale = _frame(_corpus("walk", 42, 400), "1h")
    stale["time"] = stale["time"] - pd.Timedelta(days=60)
    assert np.isnan(CPM.bias_series(df, "M15", stale)).all()
    # Mixed clock awareness: no vote.
    naive = _frame(_corpus("walk", 43, 400), "1h", tz=None)
    assert np.isnan(CPM.bias_series(df, "M15", naive)).all()
