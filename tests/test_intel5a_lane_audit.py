"""Intel5a audit: replay boundary/horizon, sparse/corrupt clocks,
aggregate coverage, coherence/aliasing of the intelligence objects,
playbook aux health, bundle partial writes, visual-QA omissions.
Degenerate inputs fail closed; nothing fabricated passes as ok."""
import copy
import os
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence import bundle as B
from goldenswing.intelligence import charts as C
from goldenswing.intelligence import data as D
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence import relationships as R
from goldenswing.intelligence import roles
from goldenswing.intelligence import setup as S
from goldenswing.intelligence import simulate as SIM
from goldenswing.intelligence import situation as SIT
from goldenswing.intelligence import timeframe as T

AS_OF = pd.Timestamp("2026-06-01 12:00", tz="UTC")
RM = roles.TimeframeRoleMap("H4", "M5", "M15", "M5", "M5", "M5",
                            "M5", "30-120m")


def frame(n=80, tfmin=5, end=None, base=4000.0, step=1.0, vol=10.0):
    end = end or (AS_OF - pd.Timedelta(minutes=tfmin))
    idx = pd.date_range(end=end, periods=n, freq=f"{tfmin}min",
                        tz="UTC")
    c = base + step * np.arange(n)
    return pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                         "close": c + 0.5, "volume": vol}, index=idx)


def bar(ts, o, h, l, c, v=10.0):
    return pd.DataFrame({"open": [o], "high": [h], "low": [l],
                         "close": [c], "volume": [v]},
                        index=pd.DatetimeIndex([ts]))


def mksetup(**kw):
    d = {"setup_id": "s1", "playbook": "qm_m5", "playbook_version": "v1",
             "direction": 1, "entry": 4000.0, "stop": 3990.0,
             "targets": [4020.0], "role_map": RM,
             "formed_ts": AS_OF - pd.Timedelta(minutes=30)}
    d.update(kw)
    return S.Setup(**d)


def state(tf="H4", structure="uptrend", quality="ok", as_of=AS_OF,
          last=None, symbol="XAUUSD", n=100, last_close=4000.0):
    if last is None:
        # On-grid last bar (intel9b pin: a D1 stamped midday).
        dur = D.TF_MINUTES[tf]
        epoch = int(as_of.timestamp()) // (dur * 60) * (dur * 60)
        last = pd.Timestamp(epoch, unit="s", tz="UTC") \
            - pd.Timedelta(minutes=dur)
    return T.TimeframeState(
        symbol=symbol, timeframe=tf, as_of=as_of, last_close_ts=last,
        last_close=last_close, structure=structure, regime="trend",
        atr=5.0, n_bars=n, data_quality=quality, source="x",
        provenance="y")


CLOSED = frame(6, 5, end=AS_OF - pd.Timedelta(minutes=5),
               base=4010.0, step=0)


# 1 replay bar opening at as_of is the first forward bar
def test_sim_boundary_bar_at_as_of_replayed():
    fwd = pd.concat([bar(AS_OF, 4005, 4006, 3985, 3995),
                     bar(AS_OF + pd.Timedelta(minutes=5),
                         4010, 4030, 4005, 4025)])
    out = SIM.simulate_setup(mksetup(), AS_OF, {"M5": CLOSED},
                             forward=fwd)
    assert out.filled and out.exit == "stop" and out.r_net == -1.0
    assert out.fill_ts == AS_OF
    fwd2 = pd.concat([bar(AS_OF, 4005, 4006, 3999, 4004),
                      bar(AS_OF + pd.Timedelta(minutes=5),
                          4010, 4012, 4008, 4011)])
    out2 = SIM.simulate_setup(mksetup(), AS_OF, {"M5": CLOSED},
                              forward=fwd2)
    assert out2.filled and out2.fill_ts == AS_OF


def test_load_forward_boundary_and_horizon(tmp_path):
    idx = pd.date_range("2026-05-30", periods=120, freq="1h",
                        tz="UTC")
    c = np.full(len(idx), 4000.0)
    df = pd.DataFrame({"ts": idx, "open": c, "high": c + 2,
                       "low": c - 2, "close": c, "volume": 1.0})
    jump = idx.get_loc(pd.Timestamp("2026-06-02 20:00", tz="UTC"))
    df.loc[jump, "high"] = 5000.0
    df.loc[jump, "close"] = 4900.0
    df.to_csv(tmp_path / "OANDA_XAU_USD_H1_20241001_20261012.csv",
              index=False)
    # Derived D1 window cannot complete inside +8h: no bar, and
    # certainly no high from after the horizon.
    out = D.load_forward(pd.Timestamp("2026-06-01 20:00", tz="UTC"),
                         "D1", hours=8, data_dir=tmp_path)
    assert len(out) == 0
    # Native H1: bar opening AT as_of included, bar opening at the
    # horizon end excluded (its window lies beyond).
    out2 = D.load_forward(AS_OF, "H1", hours=1, data_dir=tmp_path)
    assert list(out2.index) == [AS_OF]


# 2 simulate clock/grid/horizon/no-data/rejected gates
def test_simulate_gates():
    with pytest.raises(ValueError):
        SIM.simulate_setup(mksetup(), AS_OF, {},
                           forward=pd.DataFrame())
    term = mksetup()
    term.transition("rejected", "no", AS_OF)
    fwd = bar(AS_OF, 4005, 4006, 3999, 4004)
    with pytest.raises(ValueError):
        SIM.simulate_setup(term, AS_OF, {"M5": CLOSED}, forward=fwd)
    # 1-minute spacing filed as M5 is not an M5 clock.
    fwd3 = pd.concat([bar(AS_OF + pd.Timedelta(minutes=1),
                          4005, 4006, 3999, 4004),
                      bar(AS_OF + pd.Timedelta(minutes=2),
                          4010, 4030, 4005, 4025)])
    with pytest.raises(ValueError):
        SIM.simulate_setup(mksetup(), AS_OF, {"M5": CLOSED},
                           forward=fwd3)
    # A target a year later is beyond the bar horizon, not a win.
    fwd4 = pd.concat([bar(AS_OF + pd.Timedelta(minutes=5),
                          4005, 4006, 3999, 4004),
                      bar(AS_OF + pd.Timedelta(days=365),
                          4010, 4030, 4005, 4025)])
    out = SIM.simulate_setup(mksetup(), AS_OF, {"M5": CLOSED},
                             forward=fwd4)
    assert out.filled and out.exit == "expired"
    assert out.exit_ts is None
    # Gap through entry AND stop in the fill bar: exit at
    # the open (first tradable price), worse than -1R —
    # never a tidy -1R at levels price never traded.
    fwd5 = bar(AS_OF + pd.Timedelta(minutes=5),
               3980, 3985, 3975, 3982)
    out5 = SIM.simulate_setup(mksetup(), AS_OF, {"M5": CLOSED},
                              forward=fwd5)
    assert out5.filled and out5.fill_price == 4000.0
    assert out5.exit == "stop" and out5.exit_price == 3980.0
    assert out5.r_net == -2.0


def test_simulated_outcome_coherence():
    bad = [
        {"filled": True, "fill_price": None, "fill_ts": None,
             "exit": "target", "exit_price": None, "exit_ts": None,
             "r_net": None},
        {"filled": False, "fill_price": None, "fill_ts": None,
             "exit": "target", "exit_price": 4020.0, "exit_ts": AS_OF,
             "r_net": 2.0},
        {"filled": True, "fill_price": 4000.0, "fill_ts": AS_OF,
             "exit": "stop", "exit_price": 3990.0,
             "exit_ts": AS_OF - pd.Timedelta(days=9), "r_net": 1e308,
             "bars_held": 10 ** 9},
        {"filled": True, "fill_price": 4000.0, "fill_ts": AS_OF,
             "exit": "stop", "exit_price": 3990.0, "exit_ts": AS_OF,
             "r_net": 2.0},  # stop cannot pay +2R
    ]
    for kw in bad:
        with pytest.raises(ValueError):
            SIM.SimulatedOutcome(**kw)
    ok = SIM.SimulatedOutcome(False, None, None, "expired",
                              None, None, None)
    assert ok.as_dict()["exit"] == "expired"


# 3 situation corrupt-dropped / sparse clock never ok
def test_situation_corrupt_and_sparse_not_ok():
    f = frame(80, 5)
    f.iloc[-3] = [np.nan] * 5
    rec = SIT.situation_from_slice({}, {"M5": f}, AS_OF)["per_tf"]["M5"]
    assert rec["data_quality"] == "gap"
    assert rec["volatility"]["atr_state"] is None
    idx = pd.date_range(end=AS_OF - pd.Timedelta(minutes=5),
                        periods=40, freq="1D", tz="UTC")
    c = 4000 + np.arange(40) * 3.0
    sparse = pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                           "close": c + 1, "volume": 1.0}, index=idx)
    st = T.get_timeframe_snapshot("XAUUSD", "M5", AS_OF,
                                  {"M5": sparse})
    assert st.data_quality != "ok"
    rec2 = SIT.situation_from_slice(
        {}, {"M5": sparse}, AS_OF)["per_tf"]["M5"]
    assert rec2["data_quality"] != "ok"
    assert P._frame_health(sparse, D.closed_bars(sparse, "M5", AS_OF),
                           "M5", AS_OF) is not None
    # Contracting claim built on a dropped corrupt bar is absent.
    n = 120
    idx = pd.date_range(end=AS_OF - pd.Timedelta(minutes=5),
                        periods=n, freq="5min", tz="UTC")
    rng = np.where(np.arange(n) < 90, 20.0, 1.0)
    c = np.full(n, 4000.0)
    f2 = pd.DataFrame({"open": c, "high": c + rng / 2,
                       "low": c - rng / 2, "close": c,
                       "volume": 1.0}, index=idx)
    f2.iloc[-2] = [np.nan] * 5
    rec3 = SIT.situation_from_slice(
        {}, {"M5": f2}, AS_OF)["per_tf"]["M5"]
    assert rec3["data_quality"] == "gap"
    assert rec3["volatility"]["atr_state"] is None


# 4 aggregate coverage: concentrated / offset lower bars
def test_aggregate_coverage():
    idx = pd.date_range("2026-05-31", periods=12, freq="1h",
                        tz="UTC")
    c = np.full(12, 4000.0)
    h1 = pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                       "close": c + 1, "volume": 1.0}, index=idx)
    assert len(D._aggregate(h1, "24h", 1440,
                            pd.Timestamp("2026-06-01", tz="UTC"))) == 0
    idx = pd.date_range("2026-05-31", periods=120, freq="1min",
                        tz="UTC")
    c = np.full(120, 4000.0)
    m1 = pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                       "close": c + 1, "volume": 1.0}, index=idx)
    assert len(D._aggregate(
        m1, "4h", 240,
        pd.Timestamp("2026-05-31 04:00", tz="UTC"))) == 0
    idx = pd.date_range("2026-05-31 00:30", periods=24, freq="1h",
                        tz="UTC")
    off = pd.DataFrame({"open": c[:24], "high": c[:24] + 2,
                        "low": c[:24] - 2, "close": c[:24] + 1,
                        "volume": 1.0}, index=idx)
    assert len(D._aggregate(off, "24h", 1440,
                            pd.Timestamp("2026-06-01", tz="UTC"))) == 0
    # Full honest coverage still aggregates.
    idx = pd.date_range("2026-05-31", periods=24, freq="1h",
                        tz="UTC")
    full = pd.DataFrame({"open": c[:24], "high": c[:24] + 2,
                         "low": c[:24] - 2, "close": c[:24] + 1,
                         "volume": 1.0}, index=idx)
    assert len(D._aggregate(full, "24h", 1440,
                            pd.Timestamp("2026-06-01", tz="UTC"))) == 1


# 5 dedupe: divergent volume / loose tolerance
def test_dedupe_divergent_volume_and_tolerance():
    idx = pd.DatetimeIndex([AS_OF - pd.Timedelta(hours=2)] * 2
                           + [AS_OF - pd.Timedelta(hours=1)])
    df = pd.DataFrame(
        {"open": [4000, 4009, 4000], "high": [4002, 4011, 4002],
         "low": [3998, 4007, 3998], "close": [4001, 4010, 4001],
         "volume": [10, 1e15, 10]}, index=idx, dtype=float)
    out = D._dedupe_divergent(df)
    assert out.iloc[0]["open"] == 4000.0
    assert out.iloc[0]["volume"] == 10.0


# 6 subsecond grid
def test_subsecond_grid():
    idx = pd.DatetimeIndex(["2026-06-01T11:50:00.500Z",
                            "2026-06-01T11:55:00.500Z"])
    fr = pd.DataFrame({"open": [4000, 4001], "high": [4002, 4003],
                       "low": [3998, 3999], "close": [4001, 4002],
                       "volume": [1, 1]}, index=idx, dtype=float)
    assert D.grid_defects(fr, "M5") > 0
    candles = [
        {"ts": "2026-06-01T11:50:00.100Z", "open": 4000,
         "high": 4002, "low": 3998, "close": 4001, "volume": 1},
        {"ts": "2026-06-01T11:50:00.900Z", "open": 4001,
         "high": 4003, "low": 3999, "close": 4002, "volume": 1},
        {"ts": "2026-06-01T11:55:00Z", "open": 4002, "high": 4004,
         "low": 4000, "close": 4003, "volume": 1}]
    with pytest.raises(ValueError):
        C.ChartSpec("M5", AS_OF, candles=candles, title="t")


# 7 TimeframeState coherence
def test_timeframe_state_coherence():
    with pytest.raises(ValueError):
        state(last=AS_OF + pd.Timedelta(days=1)).summary()
    with pytest.raises(ValueError):
        state(n=0)
    with pytest.raises(ValueError):
        T.TimeframeState(
            symbol="X", timeframe="M5", as_of=AS_OF,
            last_close_ts=AS_OF, last_close=4000.0,
            structure="uptrend", regime="trend", atr=9.0,
            swings=({"ts": AS_OF, "price": 4000.0,
                     "kind": "high"},),
            n_bars=0, data_quality="missing")
    with pytest.raises(ValueError):
        T.TimeframeState(
            symbol="X", timeframe="M5", as_of=AS_OF,
            last_close_ts=AS_OF, last_close=4000.0,
            structure="uptrend", regime="trend", atr=9.0,
            swings=({"ts": "2026-06-01T11:00:00Z",
                     "price": 4000.0, "kind": "high",
                     "junk": object()},), n_bars=5)
    st = state()
    object.__setattr__(st, "last_close", "4000")
    with pytest.raises(ValueError):
        st.summary()
    with pytest.raises(ValueError):
        state(symbol="X" * 100000)


# 8 as_dict forgery: relationship / role map / explanation
def test_as_dict_forgery():
    r = R.Relationship("alignment", "H4", "M5", "d", "e", 0.8,
                       AS_OF)
    object.__setattr__(r, "confidence", float("nan"))
    object.__setattr__(r, "kind", "bogus")
    with pytest.raises(ValueError):
        r.as_dict()
    with pytest.raises(ValueError):
        R.RelationshipExplanation([r], "x").as_dict()
    rm = copy.deepcopy(RM)
    object.__setattr__(rm, "entry_tf", "W1")
    with pytest.raises(ValueError):
        rm.as_dict()
    with pytest.raises(ValueError):
        roles.TimeframeRoleMap("M1", "D1", None, "M1", "D1",
                               "M1", "M1,M1", "x")
    # H4 up / M5 down alone is a named reversal, not "no pair".
    expl = R.explain_relationships(
        {"H4": state("H4", "uptrend"),
         "M5": state("M5", "downtrend")})
    assert [x.kind for x in expl.relationships] == [
        "reversal_attempt"]


# 9 setup history / aliasing / geometry floors
def test_setup_history_aliasing():
    s = mksetup()
    s.transition("formed", "f", AS_OF)
    with pytest.raises(ValueError):
        s.transition("refined", "r",
                     AS_OF - pd.Timedelta(minutes=20))
    s2 = mksetup()
    s2.formed_ts = "2026-06-01T11:30:00Z"
    with pytest.raises(ValueError):
        S.validate_setup(s2)
    with pytest.raises(ValueError):
        s2.transition("formed", "f")
    rm2 = copy.deepcopy(RM)
    s3 = mksetup(role_map=rm2)
    object.__setattr__(rm2, "entry_tf", "D1")
    assert s3.role_map.entry_tf == "M5"
    S.validate_setup(s3)
    with pytest.raises(ValueError):
        mksetup(stop=4000 - 1e-9, targets=[1e7])
    with pytest.raises(ValueError):
        mksetup(setup_id="x\n<script>" + "y" * 100000)


# 10 playbook aux health + ancient candidate
def test_playbook_aux_health_and_ancient_candidate(monkeypatch):
    seen = {}

    class FakePB:
        def set_h4_frame(self, h4):
            seen["h4"] = h4

        def set_frames(self, *a):
            seen["frames"] = a

        def candidates(self, ctx):
            sig = SimpleNamespace(
                timestamp=AS_OF - pd.Timedelta(days=365), index=0,
                direction=1, entry_ref=4000.0,
                invalidation=3990.0, targets=[4020.0])
            return [SimpleNamespace(
                outcome=SimpleNamespace(signal=sig),
                thesis="ancient thesis")]

    orig = P.spec_for
    monkeypatch.setattr(
        P, "spec_for",
        lambda name: SimpleNamespace(
            native_tf="M15", refinement_tf=None,
            management_horizon="intraday",
            playbook_class=FakePB)
        if name == "levels_qm" else orig(name))
    frames = {"M15": frame(200, 15),
              "H4": frame(200, 240,
                          end=pd.Timestamp("2020-01-01", tz="UTC")),
              "M5": frame(80, 5,
                          end=pd.Timestamp("2020-01-01", tz="UTC")),
              "H1": frame(80, 60,
                          end=pd.Timestamp("2020-01-01", tz="UTC")),
              "D1": frame(80, 1440,
                          end=pd.Timestamp("2020-01-01", tz="UTC"))}
    res = P.evaluate_playbook("levels_qm", frames, {}, AS_OF)
    # Stale aux frames are an error, never threaded into the scan.
    assert res.status == "error" and res.setup is None
    # Fresh aux + ancient candidate: honest no_signal.
    frames2 = {"M15": frame(200, 15), "H4": frame(200, 240),
               "M5": frame(80, 5), "H1": frame(80, 60),
               "D1": frame(80, 1440,
                           end=pd.Timestamp("2026-05-31",
                                            tz="UTC"))}
    res2 = P.evaluate_playbook("levels_qm", frames2, {}, AS_OF)
    assert res2.status == "no_signal" and res2.setup is None


# 11 bundle aliasing / coherence
def _bundle(**kw):
    # Coherent frames/states (intel9b pin: D1/H4 frames were
    # byte-identical aliases and no state was its frame's read).
    frames = {tf: frame(80, D.TF_MINUTES[tf],
                        end=state(tf).last_close_ts)
              for tf in D.NINE_TFS}
    states = {tf: state(
        tf, last_close=float(frames[tf]["close"].iloc[-1]))
        for tf in D.NINE_TFS}
    charts = {tf: C.build_chart_spec("XAUUSD", tf, AS_OF,
                                     frames[tf], states[tf])
              for tf in D.NINE_TFS}
    a = {"symbol": "XAUUSD", "as_of": AS_OF, "feed_snapshot_id": "id",
             "charts": charts, "thesis": B.Thesis("a", "b", "c", "d"),
             "role_map": RM, "strategy_version": "v", "setup": mksetup(),
             "relationships": R.explain_relationships(states),
             "states": states, "frames": frames,
             "outcome": SIM.SimulatedOutcome(False, None, None,
                                          "expired", None, None,
                                          None),
             "setups": []}
    a.update(kw)
    return B.Bundle(**a), a


def test_bundle_coherence_and_aliasing():
    with pytest.raises(ValueError):
        _bundle(role_map=roles.TimeframeRoleMap(
            "D1", "D1", None, "D1", "D1", "D1", "D1", "swing"))
    with pytest.raises(ValueError):
        _bundle(setups=[{"playbook": "forged",
                         "r_net": float("nan"), "entry": "junk"}])
    bun, a = _bundle()
    # Caller mutation after construction cannot rewrite the record.
    a["states"]["M5"] = state(
        "M5", symbol="EURUSD",
        as_of=AS_OF - pd.Timedelta(days=30),
        last=AS_OF - pd.Timedelta(days=30))
    a["frames"]["M5"] = "junk"
    rec = bun.run_record()
    assert rec["timeframes"]["M5"]["last_close_ts"] == (
        AS_OF - pd.Timedelta(minutes=5)).isoformat()
    # Forgery on the bundle itself is refused at record time.
    bun.frames["M5"] = "junk"
    with pytest.raises(ValueError):
        bun.run_record()


def test_build_bundle_results_mismatch_no_partial_writes(
        tmp_path, monkeypatch):
    def candidate_setup(playbook="qm_m5"):
        s = mksetup(playbook=playbook)
        for stt in ("formed", "refined", "armed", "triggered",
                    "candidate"):
            s.transition(stt, stt,
                         AS_OF - pd.Timedelta(minutes=30)
                         if stt != "candidate" else AS_OF)
        return s

    monkeypatch.setattr(B, "_find_qm_setup",
                        lambda fr, as_of: candidate_setup())
    monkeypatch.setattr(
        D, "load_forward",
        lambda *a, **k: pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"]))
    frames9 = {tf: frame(100, D.TF_MINUTES[tf],
                         end=(pd.Timestamp("2026-05-31", tz="UTC")
                              if tf == "D1" else None))
               for tf in D.NINE_TFS}
    fake = SimpleNamespace(status="evaluated",
                           setup=candidate_setup("qm_m5"),
                           thesis="")
    out = tmp_path / "mismatch"
    with pytest.raises(ValueError):
        B.build_bundle("XAUUSD", AS_OF, frames9, out_dir=out,
                       results={"other_name": fake})
    assert not out.exists() or os.listdir(out) == []
    term = candidate_setup()
    term.transition("rejected", "no", AS_OF)
    fake2 = SimpleNamespace(status="evaluated", setup=term,
                            thesis="")
    out2 = tmp_path / "terminal"
    with pytest.raises(ValueError):
        B.build_bundle("XAUUSD", AS_OF, frames9, out_dir=out2,
                       results={"qm_m5": fake2})
    assert not out2.exists() or os.listdir(out2) == []


# 12 visual QA omissions / anchoring
def test_visual_qa_omissions():
    fr = frame(80, 5)
    st5 = T.get_timeframe_snapshot("XAUUSD", "M5", AS_OF,
                                   {"M5": fr})
    spec = C.build_chart_spec("XAUUSD", "M5", AS_OF, fr, st5,
                              overlays=[])
    bun = SimpleNamespace(as_of=AS_OF, charts={"M5": spec},
                          frames={"M5": fr}, setup=mksetup())
    assert not C.visual_qa(bun).passed
    # Wrong-time setup lines + zone AND lines together.
    ovs = [C.Overlay("entry", AS_OF - pd.Timedelta(hours=3),
                     4000.0, "entry", "s"),
           C.Overlay("stop", AS_OF - pd.Timedelta(hours=3),
                     3990.0, "stop", "s"),
           C.Overlay("target", AS_OF - pd.Timedelta(hours=3),
                     4020.0, "target", "s"),
           C.Overlay("zone", AS_OF - pd.Timedelta(hours=3),
                     3990.0, "zone", "s", price_end=4020.0)]
    fr2 = fr.copy()
    fr2.iloc[-1] = [4000, 4030, 3980, 4001, 10]
    # Zone + lines together is refused at construction
    # (intel8c), before QA ever sees two geometries.
    with pytest.raises(ValueError):
        C.ChartSpec(
            "M5", AS_OF,
            candles=C.build_chart_spec("XAUUSD", "M5", AS_OF, fr2,
                                       st5).candles,
            overlays=ovs, title="t")
    # Omitted interior candles: refused at spec construction,
    # and QA fails a hand-built spec that bypasses it.
    with pytest.raises(ValueError):
        C.ChartSpec("M5", AS_OF, candles=spec.candles[::7],
                    title="t")
    spec3 = SimpleNamespace(timeframe="M5", as_of=AS_OF,
                            candles=spec.candles[::7], overlays=[])
    bun3 = SimpleNamespace(as_of=AS_OF, charts={"M5": spec3},
                           frames={"M5": fr}, setup=None)
    assert not C.visual_qa(bun3).passed
