"""Scripts round9 slice B audit: replay/variant measurement.

NEW shapes beyond rounds1-8: duplicate/respelled/secret headers
pandas mangles (close.1) so duplicated() never fired, foreign-
scale (EURUSD/silver) bars measured as gold, timeframe-spacing
lies (hourly bars in an M15 file), forming last bars, gap-through
stops booked at exactly -1R, experiment inline-main epsilon risk
(round8 residual: turtle-soup / v-reversal), hierarchical-entry
one-sided zone touch + future-bar ATR, verdicts minting on
dropped nonfinite rows / missing or 1-trade books, and aliased
duplicate candidates/rows clearing sample bars.

Scratch only: loader probes write under tmp_path.
"""
from __future__ import annotations

import types
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240,
          "D1": 1440}


def _rows(tf, n=4, price=2000.0, step=None, start=None):
    step = TF_MIN[tf] if step is None else step
    start = start or datetime(2026, 1, 1)
    out = []
    for i in range(n):
        t = start + timedelta(minutes=step * i)
        out.append(f"{t:%Y-%m-%d %H:%M:%S},{price},{price + 1},"
                   f"{price - 1},{price}")
    return out


# ------------------------------------------------------- export loaders
_LOADERS = [
    ("candles_replay", "EXP", "M15"),
    ("composition_replay", "EXP", "M15"),
    ("macd_momentum_replay", "EXPORT", "M15"),
    ("owner_method_replay", "EXP", "M15"),
    ("qm_checklist_replay", "EXP", "M15"),
    ("qm_validity_replay", "EXP", "M5"),
    ("sequence_replay", "EXP", "M15"),
    ("sweep_reclaim_replay", "EXPORT", "M15"),
    ("validity_replay", "EXP", "H1"),
]
_HDR = "time,open,high,low,close"


@pytest.mark.parametrize("modname,attr,tf", _LOADERS)
def test_export_loaders_header_scale_spacing_forming(
        modname, attr, tf, tmp_path, monkeypatch):
    import importlib
    mod = importlib.import_module(modname)
    monkeypatch.setattr(mod, attr, tmp_path)
    path = tmp_path / f"mt5-{tf}-20251201-20261211.csv"

    def write(text):
        path.write_text(text)

    good = _rows(tf)
    write(_HDR + ",volume,spread\n" + "\n".join(
        r + ",10,24" for r in good) + "\n")
    assert len(mod.load(tf)) == 4  # legit optional columns

    corrupt = {
        # pandas mangles the second close to close.1: the first
        # (impostor, in-range) close was silently measured.
        "duplicate header": _HDR + ",close\n" + "\n".join(
            r + ",2000" for r in good) + "\n",
        "respelled twin": _HDR + ",Close\n" + "\n".join(
            r + ",2000" for r in good) + "\n",
        "homoglyph twin": _HDR + ",\u0441lose\n" + "\n".join(
            r + ",2000" for r in good) + "\n",
        "secret extra": _HDR + ",api_key\n" + "\n".join(
            r + ",sk-live-123" for r in good) + "\n",
        # EURUSD-scale tape in a gold export file.
        "foreign scale": _HDR + "\n" + "\n".join(
            _rows(tf, price=1.08)) + "\n",
        "btc scale": _HDR + "\n" + "\n".join(
            _rows(tf, price=90000.0)) + "\n",
        # Bars of another timeframe wearing this tf's filename.
        "spacing lie": _HDR + "\n" + "\n".join(
            _rows(tf, n=24, step=TF_MIN[tf] * 4)) + "\n",
        "dense lie": _HDR + "\n" + "\n".join(
            _rows(tf, n=24, step=max(1, TF_MIN[tf] // 4))) + "\n",
    }
    for text in corrupt.values():
        write(text)
        with pytest.raises((ValueError, KeyError)):
            mod.load(tf)
    # Forming last bar: started, not closed — its close is future.
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    start = now - timedelta(minutes=TF_MIN[tf] * 3 + TF_MIN[tf] // 2)
    write(_HDR + "\n" + "\n".join(_rows(tf, start=start)) + "\n")
    with pytest.raises((ValueError, KeyError)):
        mod.load(tf)


def test_remeasure_load_frames_header_scale_spacing_forming(tmp_path):
    import remeasure_m1bos as rm

    def write_all(mutate_tf=None, mutate=None):
        for tf in rm.TFS:
            hdr = _HDR + ",volume"
            rows = [r + ",10" for r in _rows(tf)]
            if tf == mutate_tf:
                hdr, rows = mutate(hdr, rows)
            (tmp_path / f"mt5-{tf}-20251201-20261211.csv").write_text(
                hdr + "\n" + "\n".join(rows) + "\n")

    write_all()
    assert set(rm.load_frames(tmp_path)) == set(rm.TFS)
    cases = [
        lambda hdr, rows: (hdr + ",close",
                           [r + ",2000" for r in rows]),
        lambda hdr, rows: (hdr, [r + ",10" for r in
                                 _rows("M5", price=1.08)]),
        lambda hdr, rows: (hdr, [r + ",10" for r in
                                 _rows("M5", n=24, step=60)]),
    ]
    for mutate in cases:
        write_all("M5", mutate)
        with pytest.raises(ValueError):
            rm.load_frames(tmp_path)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    write_all("M5", lambda hdr, rows: (hdr, [
        r + ",10" for r in _rows(
            "M5", start=now - timedelta(minutes=17))]))
    with pytest.raises(ValueError):
        rm.load_frames(tmp_path)


def test_heldout_load_csv_instrument_scale(tmp_path):
    import sleeves_heldout as sh
    import variant_heldout as vh
    for mod in (sh, vh):
        gold = tmp_path / "XAU_H1_2022_2024.csv"
        silver = tmp_path / "XAG_H1_2022_2024.csv"
        hdr = ",open,high,low,close,volume\n"
        gold.write_text(hdr + "\n".join(
            r + ",10" for r in _rows("H1")) + "\n")
        silver.write_text(hdr + "\n".join(
            r + ",10" for r in _rows("H1", price=30.0)) + "\n")
        assert len(mod.load_csv(gold)) == 4
        assert len(mod.load_csv(silver)) == 4
        # EURUSD in the gold file; gold in the silver file.
        gold.write_text(hdr + "\n".join(
            r + ",10" for r in _rows("H1", price=1.08)) + "\n")
        with pytest.raises(ValueError):
            mod.load_csv(gold)
        silver.write_text(hdr + "\n".join(
            r + ",10" for r in _rows("H1")) + "\n")
        with pytest.raises(ValueError):
            mod.load_csv(silver)


def test_session_validate_and_bias_order():
    import session_variants as sv

    def frame(tf="M15", price=2000.0, step=15, extra=None, n=4):
        idx = pd.date_range("2026-01-01", periods=n,
                            freq=f"{step}min", tz="UTC")
        df = pd.DataFrame(
            {"time": idx, "t": idx, "open": price,
             "high": price + 1, "low": price - 1, "close": price})
        if extra:
            df[extra] = price
        return df

    sv._validate(frame(), "M15")
    for bad in (frame(extra="close.1"), frame(extra="Close"),
                frame(price=1.08), frame(step=60, n=24)):
        with pytest.raises(ValueError):
            sv._validate(bad, "M15")
    # Index-order lie: shuffled M15 rows got the sorted bias
    # sequence pasted onto the wrong bars.
    idx = pd.date_range("2026-01-01", periods=32, freq="15min",
                        tz="UTC")
    m15 = pd.DataFrame({"t": idx, "close": 2000.0})
    h4 = pd.DataFrame({
        "t": pd.date_range("2026-01-01", periods=4, freq="4h",
                           tz="UTC"),
        "bias": [1, 1, -1, -1]})
    ordered = sv._bias_asof(m15, h4).to_numpy()
    shuffled = m15.iloc[::-1].reset_index(drop=True)
    got = sv._bias_asof(shuffled, h4).to_numpy()
    assert [str(v) for v in got] == \
        [str(v) for v in ordered[::-1]]
    dup_h4 = pd.concat([h4, h4.iloc[[1]]], ignore_index=True)
    with pytest.raises(ValueError):
        sv._bias_asof(m15, dup_h4)


def test_family_load_header_scale_spacing(tmp_path, monkeypatch):
    import family_binding_probe as fbp
    monkeypatch.setattr(fbp, "REPO_ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    name = "OANDA_XAU_USD_M15_20241001_20261012.csv"
    path = tmp_path / "data" / name
    hdr = "ts,open,high,low,close,volume"
    good = [r + ",10" for r in _rows("M15")]
    path.write_text(hdr + "\n" + "\n".join(good) + "\n")
    assert len(fbp._load(name)) == 4
    for text in (
            hdr + ",close\n" + "\n".join(r + ",2000" for r in good),
            hdr + "\n" + "\n".join(
                r + ",10" for r in _rows("M15", price=1.08)),
            hdr + "\n" + "\n".join(
                r + ",10" for r in _rows("M15", n=24, step=60))):
        path.write_text(text + "\n")
        with pytest.raises(ValueError):
            fbp._load(name)


def test_replay_hot_scalp_readers(tmp_path):
    import replay_hot_scalp as rhs
    frame = tmp_path / "frame.csv"
    good = _rows("M5")
    frame.write_text(_HDR + "\n" + "\n".join(good) + "\n")
    assert len(rhs._read_frame(frame, "M5")) == 4
    for text in (
            _HDR + ",close\n" + "\n".join(r + ",2000" for r in good),
            _HDR + ",api_key\n" + "\n".join(r + ",x" for r in good),
            _HDR + "\n" + "\n".join(_rows("M5", price=1.08)),
            _HDR + "\n" + "\n".join(_rows("M5", n=24, step=60))):
        frame.write_text(text + "\n")
        with pytest.raises(ValueError):
            rhs._read_frame(frame, "M5")
    ticks = tmp_path / "ticks.csv"
    trows = [f"2026-01-01 00:0{i}:00,2000,2000.24" for i in range(4)]
    ticks.write_text("time,bid,ask\n" + "\n".join(trows) + "\n")
    assert len(rhs._read_ticks(ticks)) == 4
    for text in (
            "time,bid,ask,bid\n" + "\n".join(
                r + ",2000" for r in trows),
            "time,bid,ask\n" + "\n".join(
                r.replace("2000", "1.08") for r in trows),
            # crossed/absurd spread: ask 100 over bid is not gold tape
            "time,bid,ask\n" + "\n".join(
                r.replace("2000.24", "2100") for r in trows)):
        ticks.write_text(text + "\n")
        with pytest.raises(ValueError):
            rhs._read_ticks(ticks)


# ------------------------------------------------------- gap-through stop
def _gap_frame():
    n = 50
    c = np.full(n, 2000.0)
    h = np.full(n, 2001.0)
    lo = np.full(n, 1999.0)
    c[6:] = 1900.0
    h[6:] = 1901.0
    lo[6:] = 1899.0
    m = types.SimpleNamespace(c=c, h=h, lo=lo, end=np.arange(n))
    return {"M5": m}, h, lo, c


def test_gap_through_stop_not_booked_minus_one():
    import deadcensus_variants as dc
    import hierarchy_variants as hv
    import playbook_quality_variants as pq
    import validity_replay as vr
    import weakest_variants as wk
    fr, h, lo, c = _gap_frame()
    # Weekend gap: whole bar ~100 below the 1990 stop (risk 10).
    # Booking -1R pretends the stop filled at its price.
    r, _ = hv.simulate_m5(fr, 5, 1, 2000.0, 1990.0)
    assert r is not None and r < -5.0
    r, _ = dc.simulate_target(fr, 5, 1, 2000.0, 1990.0, 2020.0)
    assert r is not None and r < -5.0
    for mod in (wk, pq):
        r = mod.simulate(1, 2000.0, 1990.0, 1988.0, 1.5, h, lo, c, 5)
        assert r is not None and r < -5.0
    h1 = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=50, freq="h",
                              tz="UTC"),
        "open": c, "high": h, "low": lo, "close": c})
    r, _ = vr.outcome(h1, 5, 1, 2000.0, 1990.0, 2020.0)
    assert r is not None and r < -5.0
    # Short mirror.
    fr2, _h2, _lo2, _c2 = _gap_frame()
    for arr, v in ((fr2["M5"].c, 2100.0), (fr2["M5"].h, 2101.0),
                   (fr2["M5"].lo, 2099.0)):
        arr[6:] = v
    r, _ = hv.simulate_m5(fr2, 5, -1, 2000.0, 2010.0)
    assert r is not None and r < -5.0


def test_candles_gap_through_stop_uses_open():
    import candles_replay as cr
    n = 50
    o = np.full(n, 2000.0)
    h = np.full(n, 2001.0)
    lo = np.full(n, 1999.0)
    c = np.full(n, 2000.0)
    o[7:] = 1900.0
    h[7:] = 1901.0
    lo[7:] = 1899.0
    c[7:] = 1900.0
    r = cr.simulate(o, h, lo, c, 5, 1, 5.0)
    assert r is not None and r < -5.0


# ------------------------------------------- experiment inline epsilon risk
def _ohlc_df(n=80, price=2000.0):
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price},
        index=pd.date_range("2026-01-01", periods=n, freq="h",
                            tz="UTC"))


def test_turtle_soup_short_outcome_seam():
    import experiment_mtf_turtle_soup as ts
    df = _ohlc_df()
    # Epsilon risk: timeout/target division minted ~1e11 R.
    assert ts._short_outcome(df, 5, 2000.0, 2000.000000001,
                             [1900.0]) is None
    # Stop on the wrong side of a short entry minted +1R.
    assert ts._short_outcome(df, 5, 2000.0, 1990.0, [1900.0]) is None
    # Foreign-scale / negative prices, stale far target.
    assert ts._short_outcome(_ohlc_df(price=1.08), 5, 1.08, 1.09,
                             [1.0]) is None
    assert ts._short_outcome(df, 5, -2000.0, -1990.0,
                             [-2100.0]) is None
    assert ts._short_outcome(df, 5, 2000.0, 2010.0,
                             [1000.0]) is None
    # Gap through the stop exits at the open, worse than -1R.
    gap = _ohlc_df()
    gap.iloc[6:] = [2100.0, 2101.0, 2099.0, 2100.0]
    r = ts._short_outcome(gap, 5, 2000.0, 2010.0, [1980.0])
    assert r is not None and r < -5.0
    r = ts._short_outcome(df, 5, 2000.0, 2010.0, [1980.0])
    assert r is not None and abs(r) < 3.0


def test_v_reversal_short_outcome_seam():
    import experiment_v_reversal as vr
    df = _ohlc_df()
    assert vr._short_outcome(df, 5, 2000.0, 2000.000000001) is None
    # Stop below entry: hi >= stop on bar one booked +1R "win".
    assert vr._short_outcome(df, 5, 2000.0, 1990.0) is None
    assert vr._short_outcome(_ohlc_df(price=1.08), 5, 1.08,
                             1.09) is None
    gap = _ohlc_df()
    gap.iloc[6:] = [2100.0, 2101.0, 2099.0, 2100.0]
    r = vr._short_outcome(gap, 5, 2000.0, 2010.0)
    assert r is not None and r < -5.0
    r = vr._short_outcome(df, 5, 2000.0, 2010.0)
    assert r is not None and abs(r) < 3.0


def test_hierarchical_zone_touch_and_causal_atr(monkeypatch):
    import experiment_hierarchical_entry as he
    h1 = _ohlc_df(n=10)
    sig = types.SimpleNamespace(
        direction=1, entry_zone=(2100.0, 2110.0), atr=5.0, index=2)
    m5 = pd.DataFrame(
        {"open": 2000.0, "high": 2001.0, "low": 1999.0,
         "close": 2000.0},
        index=pd.date_range("2026-01-01 01:20", periods=60,
                            freq="5min", tz="UTC"))
    monkeypatch.setattr(he, "fetch_ltf_window",
                        lambda *a, **k: m5.copy())
    # Zone far above price: low <= zone_hi on bar one is not a
    # touch — price never traded in the zone.
    assert he.simulate_hierarchical(sig, h1) is None
    # Causal ATR: huge ranges AFTER the entry bar must not enter
    # the stop-buffer ATR known at entry.
    sig2 = types.SimpleNamespace(
        direction=1, entry_zone=(1999.5, 2000.5), atr=5.0, index=2)
    wild = m5.copy()
    wild.iloc[40:] = [2000.0, 3000.0, 1000.0, 2000.0]
    monkeypatch.setattr(he, "fetch_ltf_window",
                        lambda *a, **k: wild.copy())
    seen = {}

    def fake_sim(frame, s):
        seen["atr"] = s.atr
        seen["index"] = s.index
        return "oc"

    monkeypatch.setattr(he, "simulate_signal_v2", fake_sim)
    assert he.simulate_hierarchical(sig2, h1) == "oc"
    assert seen["atr"] < 10.0


# ------------------------------------------------------- verdict honesty
def test_verdicts_refuse_dropped_or_thin_evidence():
    import candle_hier_variants as ch
    import candles_replay as cr
    import experiment_costgate as cg
    good = {"n": 40, "exp": 0.30, "h1": 0.2, "h2": 0.4,
            "nonfinite": 0, "censored": 0}
    ag = {"n": 40, "exp": 0.0, "h1": 0.0, "h2": 0.0,
          "nonfinite": 0, "censored": 0}
    base = {"n": 40, "exp": 0.0, "h1": 0.0, "h2": 0.0,
            "nonfinite": 0, "censored": 0}
    assert cr._verdict(good, ag, base) == "EARNS"
    # 500 corrupt R dropped upstream: the surviving 40 are a
    # censored sample, not an EARNS.
    assert cr._verdict({**good, "nonfinite": 500}, ag,
                       base) == "noise/thin"
    assert cr._verdict(good, ag,
                       {**base, "nonfinite": 3}) == "noise/thin"
    solo = {"n": 40, "exp": 0.1, "nonfinite": 0, "censored": 0}
    assert ch._earns(solo, good)
    assert not ch._earns(solo, {**good, "nonfinite": 9})
    assert not ch._earns({**solo, "nonfinite": 9}, good)
    # Costgate: stated negative / one-trade books cannot IMPROVE.
    b = {"return_pct": 0.0, "max_dd_pct": 1.0, "pf": 1.0,
         "trades": 40}
    f = {"return_pct": 5.0, "max_dd_pct": 1.0, "pf": 1.5,
         "trades": 40}
    assert cg.verdict(b, f)[0] == "IMPROVES"
    for bad_f in ({**f, "trades": -5}, {**f, "trades": 1},
                  {**f, "trades": True}, {**f, "trades": "40"}):
        assert cg.verdict(b, bad_f)[0] == "INCONCLUSIVE"
    # Secret-shaped metric values are not echoed into the report.
    v, why = cg.verdict(
        {**b, "return_pct": "sk-live-secret"}, f)
    assert v == "INVALID" and "sk-live-secret" not in why


def test_aliased_duplicates_clear_no_sample_bar():
    import invfloor_variants as iv
    import remeasure_m1bos as rm
    # One row object repeated: admitted/current/variant all
    # cleared n>=30 and loosened the floor on a single trade.
    row = {"r": 1.0, "inv_x": 0.35, "tgt_x": 2.0, "fric": 0.01}
    assert iv._wire_floor([row] * 90) == 0.50
    # Distinct dict copies of the same trade are still one trade
    # only if identical in every field — copies must not count
    # as independent evidence either.
    assert iv._wire_floor([dict(row) for _ in range(90)]) == 0.50
    # Nonfinite R dropped from every leg cannot pass.
    rows = ([{"r": float("nan"), "inv_x": 0.35, "tgt_x": 2.0,
              "fric": 0.01, "pb": f"p{i}"} for i in range(40)]
            + [{"r": 1.0, "inv_x": 0.60, "tgt_x": 2.0,
                "fric": 0.01, "pb": f"q{i}"} for i in range(40)])
    assert iv._wire_floor(rows) == 0.50
    # Remeasure: 30 copies of one candidate (distinct objects,
    # same entry) wired on n>=30.
    def cand():
        return types.SimpleNamespace(
            entry_index=5,
            outcome=types.SimpleNamespace(
                exit_reason="target", r_net=1.0))
    graded, _open_n, invalid = rm._graded(
        [cand() for _ in range(30)], 100)
    assert len(graded) == 1 and invalid == 29
    assert not rm.summarize(
        [c.outcome.r_net for c in graded])["wire"]


# ------------------------------------------------------- Copy-on-Write
def test_copy_on_write_loader_and_bias(tmp_path, monkeypatch):
    import candles_replay as cr
    import session_variants as sv
    monkeypatch.setattr(cr, "EXP", tmp_path)
    (tmp_path / "mt5-M15-20251201-20261211.csv").write_text(
        _HDR + "\n" + "\n".join(_rows("M15")) + "\n")
    with pd.option_context("mode.copy_on_write", True):
        df = cr.load("M15")
        before = df.copy(deep=True)
        out = df.iloc[::-1].copy()
        out["close"] = out["close"] + 1.0
        pd.testing.assert_frame_equal(df, before)
        idx = pd.date_range("2026-01-01", periods=32,
                            freq="15min", tz="UTC")
        m15 = pd.DataFrame({"t": idx, "close": 2000.0})
        h4 = pd.DataFrame({
            "t": pd.date_range("2026-01-01", periods=4, freq="4h",
                               tz="UTC"),
            "bias": [1, 1, -1, -1]})
        m15_before, h4_before = m15.copy(deep=True), h4.copy(deep=True)
        bias = sv._bias_asof(m15, h4)
        assert len(bias) == 32
        pd.testing.assert_frame_equal(m15, m15_before)
        pd.testing.assert_frame_equal(h4, h4_before)


def test_registry_unchanged_139():
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    assert len(PLAYBOOK_REGISTRY) == 139
