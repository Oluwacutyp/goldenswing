"""Round11 slice C audit (base 92aaeda).

Failing-first degenerate-input defects in the remaining playbook
modules: exact numeric gates must refuse (never crash on) huge
ints, array helpers must not coerce string/masked/lying bars,
simulators must not book foreign-scale gap fills or truncated
horizons, loaders must not escape their root, restored pending
state is capped/deduped/cursor-bound, secret-shaped text never
echoes, and callback/aliasing seams snapshot instead of trusting
a second read.  Honest controls still emit / pass.
"""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.playbooks import (
    chart_patterns as CP,
)
from goldenswing.playbooks import (
    chart_patterns_mtf as CPM,
)
from goldenswing.playbooks import (
    common as C,
)
from goldenswing.playbooks import (
    fib_extension as FIB,
)
from goldenswing.playbooks import (
    fvg_edge_m15 as FE,
)
from goldenswing.playbooks import (
    fvg_limit as FL,
)
from goldenswing.playbooks import (
    fvg_midline as FM,
)
from goldenswing.playbooks import (
    hierarchy as H,
)
from goldenswing.playbooks import (
    levels_h4 as LH,
)
from goldenswing.playbooks import (
    live_band as LB,
)
from goldenswing.playbooks import (
    macd_momentum as MAC,
)
from goldenswing.playbooks import (
    mean_reversion as MR,
)
from goldenswing.playbooks import (
    owner_method as OM,
)
from goldenswing.playbooks import (
    owner_shape as OS,
)
from goldenswing.playbooks import (
    qm_m5 as QM,
)
from goldenswing.playbooks import (
    sequence_composition as SC,
)
from goldenswing.playbooks import (
    signal_sanity as SS,
)
from goldenswing.playbooks import (
    strategy_breadth as SB,
)
from goldenswing.playbooks import (
    trend_following as TF,
)
from goldenswing.playbooks import (
    trendline_retest as TR,
)
from goldenswing.playbooks import (
    vol_expansion as VE,
)
from goldenswing.playbooks.base import (
    canonical_instrument,
    sound_ohlc_frame,
    without_junk_aux,
)
from goldenswing.playbooks.owner_method import Trigger

HUGE = 10 ** 400
SECRET = "token=abc123456789"


class EvilFloat(float):
    def __new__(cls, v=1.0, lie=4000.0):
        o = super().__new__(cls, v)
        o.lie = lie
        return o

    def __float__(self):
        return self.lie


def frame(n=100, base=4000.0, freq="1h", tz="UTC"):
    idx = pd.date_range("2026-01-05", periods=n, freq=freq, tz=tz)
    c = np.full(n, float(base))
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 2, "low": c - 2,
         "close": c, "volume": 100.0}, index=idx)


# -- exact numeric gates: huge ints refuse, never crash --------------

def test_huge_int_exact_helpers_refuse_not_crash():
    for mod in (OM, OS, SC, SB):
        assert mod._exact_dir(HUGE) == 0
        assert mod._exact_dir(-HUGE) == 0
        assert mod._finite_pos(HUGE) is None
        assert mod._finite_pos(4000.0) == 4000.0
    # strategy_breadth lacked the 1e7 price cap its siblings carry
    assert SB._finite_pos(1e308) is None
    assert SB._finite_pos(4000) == 4000.0


def test_params_huge_and_relations_fall_back():
    # Degenerate params fall back to defaults (the established
    # contract) — they must not raise OverflowError, and a
    # secret-shaped QM identity / inverted MACD lengths / fake
    # HTF clock / zero target must not survive construction.
    q = QM.QMParams(min_leg_atr=HUGE, kind=SECRET, name="x y/z")
    assert q.min_leg_atr == QM.MIN_LEG_ATR
    assert SECRET not in (q.kind, q.name)
    assert " " not in q.name and "/" not in q.name
    m = MAC.MacdParams(
        hist_strength_target=HUGE, fast_length=100, slow_length=2,
        regime_fast_length=100, regime_slow_length=2,
        htf_minutes=7, adx_target=0)
    assert m.hist_strength_target == 1.25
    assert m.fast_length < m.slow_length
    assert m.regime_fast_length < m.regime_slow_length
    assert m.htf_minutes in (1, 5, 15, 60, 240, 1440)
    assert m.adx_target > 0
    honest = MAC.MacdParams(fast_length=8, slow_length=21,
                            htf_minutes=240)
    assert (honest.fast_length, honest.slow_length,
            honest.htf_minutes) == (8, 21, 240)


def test_mean_migration_and_value_block_secret():
    assert MR._migration_ok(
        {"poc": "rising", "vah": None, "val": None,
         "poc_delta": HUGE, "vah_delta": 0, "val_delta": 0}) is False
    assert MR._value_block(
        {"status": "ok", "poc": 4000, "vah": 4010, "val": 3990,
         "day_key": SECRET, "bars": 10, "volume_basis": "tick",
         "migration": None}) is None
    honest = MR._value_block(
        {"status": "ok", "poc": 4000, "vah": 4010, "val": 3990,
         "day_key": "2026-01-05", "bars": 10,
         "volume_basis": "tick", "migration": None})
    assert honest["day_key"] == "2026-01-05"


def test_fib_variant_stats_secret_why_not_echoed():
    out = FIB.variant_stats(
        [{"r": 1.0, "tgt_r": 1.0, "mae_r": 0.0, "mfe_r": 1.0,
          "session": "asia", "why": SECRET},
         {"r": -1.0, "tgt_r": 1.5, "mae_r": 1.0, "mfe_r": 0.0,
          "session": "asia", "why": "stop"}])
    assert SECRET not in str(out)
    assert out["n"] == 2 and out["why"].get("stop") == 1


def test_owner_shape_init_error_does_not_echo_secret():
    with pytest.raises(ValueError) as exc:
        OS.OwnerShapePlaybook(direction_mode=SECRET)
    assert SECRET not in str(exc.value)
    with pytest.raises(ValueError) as exc:
        OS.OwnerShapePlaybook(confirmation_tf=SECRET)
    assert SECRET not in str(exc.value)


def test_canonical_instrument_secret_and_long_refuse():
    assert canonical_instrument(SECRET) == ""
    assert canonical_instrument("X" * 200) == ""
    assert canonical_instrument("XAUUSDm") == "XAUUSD"
    assert canonical_instrument("GC=F") == "GC=F"
    assert canonical_instrument("EURUSD") == "EURUSD"


def test_secret_bytes_and_synonyms_and_deep():
    assert SS.secret_free_facts({"x": b"token=abc123456"}) is False
    assert SS.secret_free_facts({"x": bytearray(b"token=abc123456")}) is False
    assert LB.facts_secret_free({"x": b"token=abc123456"}) is False
    assert SS.secret_shaped("cookie: abc123456789") is True
    assert SS.secret_shaped("session_id=abc123456789") is True
    assert SS.secret_shaped("mnemonic: abc123456789") is True
    deep = cur = []
    for _ in range(5000):
        nxt = []
        cur.append(nxt)
        cur = nxt
    assert LB.facts_secret_free(deep) is False
    assert SS.secret_free_facts({"x": "plain fact"}) is True
    assert LB.facts_secret_free({"x": "plain fact"}) is True


# -- array coercion: string / masked / lying bars mint nothing ------

def test_array_helpers_refuse_coerced_bars():
    assert not np.isfinite(OM.sma(["4000"] * 60, 50)).any()
    assert not np.isfinite(OM.sma([EvilFloat()] * 60, 50)).any()
    masked = np.ma.masked_array([4000.0] * 60,
                                 mask=[0] * 59 + [1])
    assert not np.isfinite(OM.sma(masked, 50)).any()
    assert OM.sma(np.full(60, 4000.0), 50)[-1] == 4000.0
    assert OM.swings(["4000", "4001", "4002", "4001", "4000"],
                     ["3990"] * 5) == []
    assert OS._swings_fast(["4000", "4001", "4002", "4001", "4000"],
                           ["3990"] * 5) == []
    # inverted neighbour bar: no swing from an impossible window
    assert OM.swings([4000, 4000, 4010, 4000, 4000],
                     [3990, 4020, 4000, 3990, 3990]) == []
    assert OM.swings([4000, 4001, 4002, 4001, 4000],
                     [3990] * 5) == [(2, 4002.0, 1)]
    assert SB._pattern_arrays(["4000"] * 5, ["4002"] * 5,
                              ["3998"] * 5, ["4001"] * 5, 4, 1) is None
    assert SC._confirm_arrays(["4000"] * 5, ["4002"] * 5,
                              ["3998"] * 5, ["4001"] * 5, 4, 1) is None
    assert not np.isfinite(MAC._sma(["4000"] * 60, 50)).any()
    assert not np.isfinite(H._wma_series(["4000"] * 60, 50)).any()
    assert not np.isfinite(H._mean_deviation(["4000"] * 60, 50)).any()
    assert not np.isfinite(TF.ema(masked, 50)).any()
    assert TF.ema(np.full(60, 4000.0), 50)[-1] == pytest.approx(4000.0)
    trig = Trigger("k", 0, 1, 4000.0, 3990.0, 4015.0)
    assert FIB.excursions(
        np.ma.masked_array([4010.0] * 5, mask=[0, 0, 1, 0, 0]),
        [3990.0] * 5, trig, 3) == (0.0, 0.0)


def test_macd_ma_helpers_fail_closed():
    x = np.arange(60.0) + 4000.0
    assert not np.isfinite(MAC._ema(x, 0)).any()
    assert not np.isfinite(MAC._rma(x, 0)).any()
    assert not np.isfinite(MAC._ma(x, 50, "bogus")).any()
    assert np.isfinite(MAC._ma(x, 50, "EMA")[-1])
    # mismatched ADX arrays: no silent truncation to the shortest
    out = MAC._adx(np.ones(10) * 4002, np.ones(5) * 3998,
                   np.ones(10) * 4000, 14, 14)
    assert len(out) == 10 and not np.isfinite(out).any()


def test_chart_mtf_arrays_and_bias_clock():
    # mismatched rectangle arrays refuse, never broadcast-crash
    top, bot = CPM._rectangle_arrays(np.ones(100) * 4000,
                                     np.ones(50) * 3990)
    assert not np.isfinite(top).any() and not np.isfinite(bot).any()
    out = CPM._rounding_arrays(["4000"] * 100, ["4002"] * 100)
    assert not np.isfinite(out[0]).any()
    # naive bias frame against aware pattern frame: no crash, no vote
    bias = CPM.bias_series(frame(100, freq="1h"), "H1",
                           frame(100, freq="4h", tz=None))
    assert not np.isfinite(bias).any()
    # foreign-scale bias frame votes nothing
    bias = CPM.bias_series(frame(300, freq="15min"), "M15",
                           frame(300, base=1.08, freq="1h"))
    assert not np.isfinite(bias).any()


def test_chart_patterns_wrong_clock_or_scale():
    # M5-spaced frame labelled H1 + foreign H4: no patterns at all
    assert CP.chart_pattern2_trades(frame(300, freq="5min"),
                                    frame(300, freq="4h")) == {}
    assert CP.chart_pattern2_trades(frame(300, freq="1h"),
                                    frame(300, base=1.08,
                                          freq="4h")) == {}


# -- simulators: foreign gaps / truncated horizons book nothing -----

def test_simulators_foreign_gap_and_truncation():
    df = frame(20)
    df.loc[df.index[6], ["open", "high", "low", "close"]] = \
        [1.08, 1.09, 1.07, 1.08]
    trig = Trigger("k", 5, 1, 4000.0, 3990.0, 4015.0)
    assert OM.simulate(df, trig, timeout=10) is None
    assert SB.simulate(df, 5, 1, 3990.0, timeout=10) is None
    # truncated horizon is unmeasured, never a booked timeout R
    assert SB.simulate(frame(20), 18, 1, 3990.0, timeout=96) is None
    # honest stop/target still book
    df2 = frame(120)
    df2.loc[df2.index[6], ["open", "high", "low", "close"]] = \
        [4000.0, 4020.0, 3999.0, 4016.0]
    assert SB.simulate(df2, 5, 1, 3990.0, timeout=96) > 1.0
    assert OM.simulate(df2, trig, timeout=96)["why"] == "target"


def test_trend_simulate_exact_and_truncated():
    ctx = TF.TrendContext({"M15": frame(30, freq="15min")}, "M15")
    trig = Trigger("k", 5, 1, 4000.0, 3990.0, 4015.0)
    # horizon (960 M15 bars) far beyond the frame: unmeasured
    assert TF.simulate_exit(ctx, trig, "fixed15") is None
    # string entry dress never coerces
    bad = Trigger("k", 5, 1, "4000", 3990.0, 4015.0)
    assert TF.simulate_exit(ctx, bad, "fixed15") is None
    # honest target inside a long-enough frame still books
    df = frame(1100, freq="15min")
    df.loc[df.index[6], ["open", "high", "low", "close"]] = \
        [4000.0, 4020.0, 3999.0, 4016.0]
    ctx2 = TF.TrendContext({"M15": df}, "M15")
    out = TF.simulate_exit(ctx2, trig, "fixed15")
    assert out["why"] == "target" and out["r"] > 1.0


def test_trend_evidence_exact_score():
    pb = TF.TrendBreakoutHoldPlaybook()
    ok, _ = pb._check_evidence(
        {"trend_score": "3.0", "exit_mode": "fixed3"}, 1)
    assert ok is False
    ok, _ = pb._check_evidence(
        {"trend_score": 99.0, "exit_mode": "fixed3"}, 1)
    assert ok is False
    ok, _ = pb._check_evidence(
        {"trend_score": 3.0, "exit_mode": "fixed3",
         "components": {"d1_struct": "1"}}, 1)
    assert ok is False
    ok, _ = pb._check_evidence(
        {"trend_score": 3.0, "exit_mode": "fixed3",
         "components": {"d1_struct": 1.0}}, 1)
    assert ok is True


def test_common_promotion_and_floor_coherence():
    # finite PF with zero losses and all wins is incoherent:
    # a wins-only book has infinite PF by construction
    ok, _ = C.promotion_verdict(
        {"trades": 30, "total_r": 10.0, "pf": 2.0,
         "wins": 30, "losses": 0})
    assert ok is False
    ok, _ = C.promotion_verdict(
        {"trades": 30, "total_r": 10.0, "pf": float("inf"),
         "wins": 30, "losses": 0})
    assert ok is True
    # entry_bar beyond the frame must not select swings from
    # bars that do not exist yet
    h = [4002.0] * 20
    lo = [3998.0] * 20
    assert C.floor_aware_invalidation(
        h, lo, 4000.0, 1, 5.0, 10 ** 9,
        extra_levels=[3995.0]) is None
    assert C.floor_aware_invalidation(
        h, lo, 4000.0, 1, 5.0, 19,
        extra_levels=[1.08]) is None


def test_sound_frame_respelled_twin_and_aux():
    df = frame(10)
    df["Close"] = 1.08
    assert sound_ohlc_frame(df) is False
    df = frame(10)
    df["volume"] = -5.0
    assert sound_ohlc_frame(df) is False
    df = frame(10)
    df["spread"] = -1.0
    assert sound_ohlc_frame(df) is False
    assert sound_ohlc_frame(frame(10)) is True
    # Junk aux composed: neutralised to the all-NaN absent
    # marker, the sound chart survives (battery69: round11's
    # finite-aux check refused the marker itself, so _norm
    # returned None and _prep_frame crashed).  Direct gates
    # stay shut: inf/partial-NaN aux is refused whole, and
    # present-but-junk never reads as a dropped column.
    for junk in ("x", -5.0, np.inf, np.nan):
        df = frame(10)
        df["tick_volume"] = junk
        out = without_junk_aux(df)
        assert "tick_volume" in out.columns
        assert out["tick_volume"].isna().all()
        assert sound_ohlc_frame(out) is True
    df = frame(10)
    df["tick_volume"] = np.inf
    assert sound_ohlc_frame(df) is False
    df = frame(10)
    df["tick_volume"] = 100.0
    df.loc[df.index[3], "tick_volume"] = np.nan
    assert sound_ohlc_frame(df) is False
    assert sound_ohlc_frame(without_junk_aux(df)) is True
    df = frame(10)
    df["tick_volume"] = np.nan
    assert sound_ohlc_frame(df) is True  # absent marker


# -- loader: root escape / URL / symlink ------------------------------

def test_strategy_load_root_escape(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.csv"
    frame(10, freq="15min").to_csv(outside, index=False)
    link = root / "mt5-M15-20251201-20261211.csv"
    link.symlink_to(outside)
    with pytest.raises((ValueError, OSError)):
        SB.load("M15", root=str(root))
    with pytest.raises((ValueError, OSError)):
        SB.load("M15", root="https://example.invalid/root")
    with pytest.raises((ValueError, OSError)):
        SB.load("M15", root="~nosuchuser/root")
    # honest in-root file still loads and is a sound frame
    link.unlink()
    frame(10, freq="15min").to_csv(link, index=False)
    out = SB.load("M15", root=str(root))
    assert len(out) == 10 and sound_ohlc_frame(out)
    # corrupt CSV content refuses instead of riding downstream
    bad = frame(10, freq="15min")
    bad.loc[bad.index[3], "close"] = -1.0
    bad.to_csv(link, index=False)
    with pytest.raises((ValueError, OSError)):
        SB.load("M15", root=str(root))


# -- restored pending: caps / dedupe / cursor -------------------------

def test_restored_caps_and_cursor():
    # QM pivots: bounded, most-recent kept
    pb = QM.QMM5Playbook()
    piv = [{"index": i, "price": 4000.0 + (10 if i % 2 else -10),
            "side": 1 if i % 2 else -1} for i in range(5000)]
    pb.import_state({"processed": 4999, "pivots": piv,
                     "pending": [], "broken": []})
    assert 0 < len(pb._engine.pivots) <= 1000
    assert pb._engine.pivots[-1].index == 4999
    # FVG-limit consumed: future indices and unbounded sets refuse
    pb = FL.FVGLimitPlaybook()
    pb.import_state({"processed": 50000,
                     "consumed": list(range(50000)) + [999999],
                     "tracker": {}})
    assert 0 < len(pb._consumed) <= 10000
    assert max(pb._consumed) <= 50000
    # trendline pending capped
    pb = TR.TrendlineRetestPlaybook()
    rec = {"slope": 0.0, "a1i": 0, "a1p": 4000.0, "break_bar": 10,
           "d_trade": 1, "away": 0, "traded": False, "armed": True}
    pb.import_state({"processed": 10, "pending": [
        dict(rec, a1p=4000.0 + i * 0.001) for i in range(5000)]})
    assert 0 < len(pb._pending) <= 1000
    # levels-H4 signalled: future bars never restore
    pb = LH.LevelsH4SupBuyPlaybook()
    pb.import_state({"processed": 10,
                     "signalled": [[4000.0, 9999], [4001.0, 5]],
                     "pivots": [], "pending": [], "broken": [],
                     "qm_prev": []})
    assert pb._signalled == {(4001.0, 5)}
    # vol processed_ts: secret/control text never restores
    pb = VE.VolExpansionEscapePlaybook()
    pb.import_state({"processed": 5, "processed_ts": SECRET})
    assert pb._processed_ts is None
    pb.import_state({"processed": 5,
                     "processed_ts": "2026-01-05T00:00:00+00:00"})
    assert pb._processed_ts == "2026-01-05T00:00:00+00:00"


def test_fvg_edge_and_midline_restore_bounds():
    pb = FE.FVGEdgeM15Playbook()
    zones = [{"mid_idx": i, "direction": 1, "top": 9000.0,
              "bottom": 1000.0, "time_s": 0.0,
              "order_placed": False, "mitigated": False}
             for i in range(50)]
    pb.import_state({"processed": 100, "zones": zones,
                     "pending": None, "pos": None})
    # absurd zone width (8000 on a gold-scale top) never restores
    assert pb._machine is None or len(pb._machine.zones) == 0
    # midline pending: mid must be the zone midpoint, width sane
    pb = FM.FVGMidlinePlaybook()
    setup = {"index": 10, "direction": 1, "mid": 1000.0,
             "stop": 990.0, "atr": 5.0, "choch_index": 8,
             "zone_top": 9000.0, "zone_bottom": 1000.0}
    pb.import_state({"processed": 20, "pending": [setup]})
    assert pb._pending == []


# -- secret / aliasing / TOCTOU ---------------------------------------

def test_signal_sane_live_stop_targets_bound():
    df = frame(20)
    sig = NS(direction=1, index=5, entry_ref=4000.0,
             invalidation=3990.0, broker_stop=3990.0,
             targets=[4015.0], kind="k", score=80.0, atr=5.0,
             timestamp=df.index[5], entry_zone=(4000.0, 4000.0),
             factors=["k"], sweep_index=None,
             live_context={"direction": 1, "entry": 4000.0,
                           "invalidation": 3990.0, "stop": 1.0,
                           "targets": [1.0], "target": 4015.0})
    ctx = NS(df=df, instrument="XAUUSD")
    ok, _ = SS.signal_sane(sig, ctx)
    assert ok is False
    sig.live_context.update(stop=3990.0, targets=[4015.0])
    ok, _ = SS.signal_sane(sig, ctx)
    assert ok is True


def test_live_band_forged_atr_refuses():
    df = frame(20)
    sig = NS(direction=1, index=5, entry_ref=3500.0,
             invalidation=3000.0, broker_stop=3000.0,
             targets=[3600.0], kind="k", score=80.0, atr=3000.0,
             timestamp=df.index[5], entry_zone=(3500.0, 3500.0),
             factors=["k"], sweep_index=None, live_context={})
    ctx = NS(df=df, instrument="XAUUSD")
    ok, _ = LB.live_band_ok(sig, ctx)
    assert ok is False


def test_sequence_ctx_evil_getter_and_dedupe_entry():
    class EvilCtx:
        @property
        def bias(self):
            raise RuntimeError("boom")

    assert SC._snapshot_ctx(frame(100, freq="15min"),
                            EvilCtx()) is None
    # same bar/dir/stop/target but different entry = two setups,
    # not one vote silently dropped
    out = SC._dedupe_triggers(
        [Trigger("a", 5, 1, 4000.0, 3990.0, 4015.0),
         Trigger("b", 5, 1, 4001.0, 3990.0, 4015.0)], 100)
    assert len(out) == 2
    out = SC._dedupe_triggers(
        [Trigger("a", 5, 1, 4000.0, 3990.0, 4015.0),
         Trigger("b", 5, 1, 4000.0, 3990.0, 4015.0)], 100)
    assert len(out) == 1


def test_setters_snapshot_caller_mutation():
    # situation dict mutated after threading must not rewrite scan
    pb = VE.VolExpansionEscapePlaybook()
    snap = {"situation_id": "s1", "per_tf": {}}
    pb.set_situation(snap)
    snap["situation_id"] = SECRET
    assert pb._situation["situation_id"] == "s1"
    pb = MR.MeanReversionExtensionFadePlaybook()
    snap = {"situation_id": "s1"}
    pb.set_situation(snap)
    snap["situation_id"] = SECRET
    assert pb._situation["situation_id"] == "s1"
    # threaded frames are owned copies
    pb = OS.OwnerShapePlaybook()
    m5, h1, h4 = (frame(300, freq="5min"), frame(300, freq="1h"),
                  frame(300, freq="4h"))
    pb.set_frames(m5, h1, h4)
    m5.loc[m5.index[0], "close"] = 1.08
    assert pb._m5_df["close"].iloc[0] == 4000.0


def test_owner_shape_floor_and_render_coherence():
    # foreign-scale stop/target with a forged huge ATR is not a
    # passing floor
    legs = OS.floor_legs(4000.0, 1000.0, 9000.0, 1, 3000.0)
    assert legs["floor_passed"] is False
    legs = OS.floor_legs(4000.0, 3995.0, 4007.5, 1, 5.0)
    assert legs["floor_passed"] is True
    # render must not call wrong-side geometry a signal
    text = OS.render_assessment(
        {"direction": 1, "entry": 4000.0, "stop": 4010.0,
         "target": 3990.0, "floor_passed": True,
         "floor_inv_x": 1.0, "floor_tgt_x": 1.5,
         "owner_shape": {"trigger": "breaker"}})
    assert "SIGNAL" not in text.splitlines()[0]


def test_hierarchy_forged_frame_and_setups():
    df = frame(300, freq="15min")
    f = H._F("M15", df)
    assert H._frame_sound(f, "M15") is True
    f.ema200 = np.full(len(df), 1.08)
    assert H._frame_sound(f, "M15") is False
    f = H._F("M15", df)
    f.end_ns = np.zeros(len(df), dtype=np.int64)
    assert H._frame_sound(f, "M15") is False
    # setup rows are plain copies; mutating the caller's row
    # after the gate must not rewrite the accepted setup
    row = [pd.Timestamp("2026-01-05", tz="UTC"), 1, 3990.0, 4000.0]
    out = H._sound_setups([row])
    row[2] = 1.0
    assert out[0][2] == 3990.0


def test_registry_still_139():
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
