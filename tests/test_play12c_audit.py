"""Round12 slice C audit (base 2eace63).

New angles beyond rounds 1-11 in the remaining playbook
modules: plain-English/plural/compound/reversed secret
vocabulary and triple encoding in situation snapshots, tags
and setup kinds; wrapper/nested secret dicts; contradictory
fact twins beside exact restored keys (honest sweep_index /
session_* / pin_bar facts survive); foreign-scale and
mislabelled-clock facts voting; geometry incoherence in
restored triples/lines; simulators booking foreign-scale
gap fills or truncated horizons; huge-int crashes; masked
array coercion; strategy_breadth/ob_definitions load escape
(URL/symlink/traversal/TOCTOU swap); hierarchy cache/frame
mutation; callback TOCTOU on restored records.  Honest
shapes still emit / pass.  Destructive probes run in
tmp_path scratch only.
"""
import base64
import os
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.playbooks import fib_extension as FIB
from goldenswing.playbooks import fvg_limit as FL
from goldenswing.playbooks import fvg_midline as FM
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import levels_h4 as LH
from goldenswing.playbooks import macd_momentum as MAC
from goldenswing.playbooks import mean_reversion as MR
from goldenswing.playbooks import ob_definitions as OB
from goldenswing.playbooks import order_block as OBK
from goldenswing.playbooks import owner_method as OM
from goldenswing.playbooks import qm_checklist as QC
from goldenswing.playbooks import qm_m5 as QM
from goldenswing.playbooks import range_regime as RR
from goldenswing.playbooks import retracement_trap as RT
from goldenswing.playbooks import sequence_composition as SC
from goldenswing.playbooks import strategy_breadth as SB
from goldenswing.playbooks import trend_momentum as TM
from goldenswing.playbooks import trendline_retest as TR
from goldenswing.playbooks import v_reversal as VR
from goldenswing.playbooks import vol_expansion as VE
from goldenswing.playbooks.owner_method import Trigger

HUGE = 10 ** 400
TOK = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002
SK = "-".join(["sk", "live", TOK])  # noqa: FLY002


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def frame(n=300, base=4000.0, freq="15min", tz="UTC"):
    idx = pd.date_range("2026-01-05", periods=n, freq=freq, tz=tz)
    c = np.full(n, float(base))
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 2, "low": c - 2,
         "close": c, "volume": 100.0}, index=idx)


def _csv(path, n=100, freq="15min", base=4000.0):
    frame(n, base=base, freq=freq).to_csv(path, index=False)


# -- load escape: ob_definitions mirrors strategy_breadth, both
#    fd-pin against a mid-read symlink swap -------------------

def test_ob_load_escape_foreign_mislabelled(tmp_path):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    _csv(outside / "mt5-M15-20251201-20261211.csv")
    os.symlink(outside / "mt5-M15-20251201-20261211.csv",
               root / "mt5-M15-20251201-20261211.csv")
    _csv(root / "mt5-H1-20251201-20261211.csv", freq="1h")
    for mod in (SB, OB):
        with pytest.raises(ValueError):
            mod.load("M15", root=str(root))  # symlink escape
        with pytest.raises(ValueError):
            mod.load("M15", root="https://example.invalid/x")
        with pytest.raises(ValueError):
            mod.load("M15", root="~root/x")
        with pytest.raises(ValueError):
            mod.load("M15s", root=str(root))
        assert len(mod.load("H1", root=str(root))) == 100
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    _csv(foreign / "mt5-M15-20251201-20261211.csv", base=1.08)
    mislabelled = tmp_path / "mislabelled"
    mislabelled.mkdir()
    _csv(mislabelled / "mt5-M15-20251201-20261211.csv", freq="1h")
    for mod in (SB, OB):
        with pytest.raises(ValueError):
            mod.load("M15", root=str(foreign))
        with pytest.raises(ValueError):
            mod.load("M15", root=str(mislabelled))


def test_load_toctou_swap_never_reads_attacker(tmp_path,
                                                monkeypatch):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    _csv(root / "mt5-M15-20251201-20261211.csv", base=4000.0)
    _csv(outside / "mt5-M15-20251201-20261211.csv", base=4100.0)
    real_read_csv = pd.read_csv
    for mod in (SB, OB):
        target = root / "mt5-M15-20251201-20261211.csv"
        if target.is_symlink() or not target.exists():
            target.unlink(missing_ok=True)
            _csv(target, base=4000.0)

        def swapping_read_csv(*args, _target=target, **kwargs):
            # Attacker swaps the CSV name for an outside
            # symlink between resolve and read.
            _target.unlink(missing_ok=True)
            os.symlink(outside / "mt5-M15-20251201-20261211.csv",
                       _target)
            return real_read_csv(*args, **kwargs)

        monkeypatch.setattr(mod.pd, "read_csv", swapping_read_csv)
        try:
            out = mod.load("M15", root=str(root))
            assert float(out["close"].iloc[0]) == 4000.0
        except ValueError:
            pass  # refusing the swapped file is also closed
        finally:
            monkeypatch.setattr(mod.pd, "read_csv", real_read_csv)
            target.unlink(missing_ok=True)
            _csv(target, base=4000.0)


# -- ob_definitions: huge ints, secret kind/evidence, sim ----

def test_ob_exact_huge_and_stats_summarize_bounds():
    assert OB._exact_num(HUGE) is None
    assert OB.stats([HUGE]) == {"n": 0}
    assert OB.stats([1.0, -1.0])["n"] == 2
    ev = {k: 1 for k in OB.CRITERIA}
    assert OB.summarize(frame(100), [
        {"bar": 1, "score": 7, "touch": 1, "evidence": ev},
    ])["all"] == {"n": 0}  # missing r: absent, never KeyError
    assert OB.summarize(frame(100), [
        {"bar": 99999, "score": 999, "touch": -5, "r": 2.0,
         "evidence": ev},
    ])["all"] == {"n": 0}  # future bar / impossible score
    honest = {"bar": 10, "score": 5, "touch": 1, "r": 2.0,
              "evidence": ev}
    out = OB.summarize(frame(100), [honest, dict(honest)])
    assert out["all"]["n"] == 1  # twin trade counted once


def test_ob_setup_kind_evidence_secret_and_twins():
    base = {"direction": 1, "top": 4010, "bottom": 3990,
            "mid": 4000, "atr": 5, "formed": 10,
            "evidence": {"displacement": 1}}
    assert OB._setup_ok(
        {**base, "kind": "login code: " + TOK}, 100) is None
    assert OB._setup_ok(
        {**base, "evidence": {"login_code": 1}}, 100) is None
    assert OB._setup_ok(
        {**base, "evidence": {"data": {"login_code": 1}}},
        100) is None
    assert OB._setup_ok({**base, "Direction": -1}, 100) is None
    honest = OB._setup_ok(
        {**base, "kind": "ob", "sweep_index": 3,
         "session_asia": True, "pin_bar": True}, 100)
    assert honest is not None and honest["kind"] == "ob"


def _ob_setup():
    return {"direction": 1, "top": 4002, "bottom": 3998,
            "mid": 4000, "atr": 4, "formed": 10, "ob_bar": 9,
            "evidence": {k: 1 for k in OB.CRITERIA
                         if k != "first_touch"}}


def test_ob_simulate_foreign_gap_and_truncated():
    df = frame(100)
    df.iloc[12, df.columns.get_loc("open")] = 40.0
    df.iloc[12, df.columns.get_loc("low")] = 39.0
    df.iloc[12, df.columns.get_loc("high")] = 41.0
    df.iloc[12, df.columns.get_loc("close")] = 40.0
    out = OB.simulate_setup(df, _ob_setup())
    assert out is None or out.get("r") is None
    # Horizon beyond the data with no exit hit is unmeasured,
    # never a mark-to-market booking at the last bar.
    out = OB.simulate_setup(frame(15), _ob_setup(), horizon=400)
    assert out is None or out.get("r") is None
    # Honest full-horizon stop still books.
    df = frame(500)
    df.iloc[20, df.columns.get_loc("low")] = 3990.0
    out = OB.simulate_setup(df, _ob_setup(), horizon=400)
    assert out is not None and out["r"] < 0


# -- macd: huge score, foreign bias, masked coercion ---------

def test_macd_huge_score_foreign_bias_masked():
    assert MAC._exact_score(HUGE) is None
    assert MAC.grade_of(HUGE) == "C"
    assert MAC.regime_state_of(HUGE) == "CHOP"
    assert TOK not in MAC.dashboard_line(
        {"regime_score": HUGE, "bias": "login code: " + TOK})
    bias = MAC.bias_series(frame(300),
                           frame(300, base=1.08, freq="1h"),
                           frame(300))
    assert not np.any(bias)  # foreign H1 never votes
    out = MAC.compute_indicators(
        np.ma.masked_array(np.full(60, 4000.0),
                           mask=[0] * 59 + [1]),
        np.full(60, 4002.0), np.full(60, 3998.0),
        np.full(60, 4000.0), MAC.DEFAULT_PARAMS)
    assert not np.isfinite(out["macd"]).any()


# -- qm_m5 / qm_checklist ------------------------------------

def test_qm_triple_foreign_and_simulate_foreign():
    tr = {"direction": -1,
          "p0": {"index": 0, "price": 4000, "side": 1},
          "p1": {"index": 5, "price": 40, "side": -1},
          "p2": {"index": 10, "price": 3995, "side": 1}}
    assert QM._Triple.from_dict(tr) is None
    honest = {**tr, "p1": {"index": 5, "price": 3990, "side": -1}}
    assert QM._Triple.from_dict(honest) is not None
    assert QM._Triple.from_dict(
        {**honest, "Direction": 1}) is None
    touch = QM._Touch(direction=1, touch_index=50,
                      qm_level=4000, head=3990, neckline=4020,
                      break_index=40, p0_index=0, p1_index=10,
                      p2_index=20, atr=5)
    o = np.full(100, 4000.0)
    h, l, c = o + 2, o - 2, o.copy()
    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    o2[51], h2[51], l2[51], c2[51] = 40.0, 41.0, 39.0, 40.0
    assert QM._simulate(touch, o2, h2, l2, c2) is None
    assert QM._simulate(touch, ["4000"] * 100, h, l, c) is None
    assert QM._simulate(
        touch, o, np.full(100, 3990.0),
        np.full(100, 4010.0), c) is None  # inverted bars
    neg = QM._Touch(direction=1, touch_index=50, qm_level=4000,
                    head=3990, neckline=4020, break_index=40,
                    p0_index=0, p1_index=10, p2_index=20, atr=5,
                    clock_expiry=True, max_hold_bars=-5)
    assert QM._simulate(neg, o, h, l, c) is None
    assert QM._simulate(touch, o, h, l, c) is not None


def test_qm_checklist_huge_and_masked():
    arr = [np.full(100, 4000.0), np.full(100, 4002.0),
           np.full(100, 3998.0), np.full(100, 4000.0)]
    touch = NS(direction=1, touch_index=50, break_index=40,
               tags=["sweep_head"], qm_level=HUGE, target_r=2.0,
               p2_index=20)
    assert QC.checklist_evidence(touch, *arr)["conviction"] == 0.0
    touch = NS(direction=1, touch_index=50, break_index=40,
               tags=[], qm_level=4000, target_r=HUGE,
               p2_index=20)
    assert QC.checklist_evidence(touch, *arr)["conviction"] == 0.0
    masked = [np.ma.masked_array(a, mask=[0] * 99 + [1])
              for a in arr]
    touch = NS(direction=1, touch_index=50, break_index=40,
               tags=[], qm_level=4000, target_r=2.0, p2_index=20)
    assert QC.checklist_evidence(
        touch, *masked)["conviction"] == 0.0
    assert QC.checklist_evidence(touch, *arr)["conviction"] != 0.0


# -- hierarchy cache / frame mutation -------------------------

def test_hierarchy_frame_and_cache_mutation():
    df = frame(300)
    f = H._prep_frame("M15", df)
    close0 = float(f.c[10])
    df.iloc[10, df.columns.get_loc("close")] = 9999.0
    # The cached prep is its own snapshot: caller mutation of
    # the source frame rewrites neither arrays nor df.
    assert float(f.c[10]) == close0
    assert float(f.df["close"].iloc[10]) == close0
    assert H._frame_sound(f, "M15")
    with pytest.raises(ValueError):
        f.c[10] = 9999.0  # cached arrays are frozen
    bos = H._prep_bos(f)
    bos.append("junk")
    assert "junk" not in H._prep_bos(f)  # copy out, no poison


# -- levels_h4 tags / restored twins --------------------------

def _touch_dict(**over):
    td = {"direction": 1, "touch_index": 50, "qm_level": 4000,
          "head": 3990, "neckline": 4020, "break_index": 40,
          "p0_index": 0, "p1_index": 10, "p2_index": 20,
          "atr": 5, "tags": ["sweep_head"],
          "stop_buffer_atr": 0.25, "max_hold_bars": 24,
          "min_target_r": 1.5}
    td.update(over)
    return td


def test_levels_touch_tags_secret_and_twins():
    assert LH._touch_from_dict(_touch_dict()) is not None
    assert LH._touch_from_dict(
        _touch_dict(tags=["login code: " + TOK])) is None
    assert LH._touch_from_dict(
        _touch_dict(tags=["one-time codes"])) is None
    assert LH._touch_from_dict(
        _touch_dict(Direction=-1)) is None
    assert LH._touch_from_dict(
        _touch_dict(sweep_index=3, session_asia=True,
                    pin_bar=True)) is not None


def test_restored_record_twins_refused_honest_survive():
    assert OBK._restored_ob(
        {"direction": 1, "top": 4010, "bottom": 3990,
         "ob_idx": 1, "formed_idx": 3,
         "Direction": -1}) is None
    assert OBK._restored_ob(
        {"direction": 1, "top": 4010, "bottom": 3990,
         "ob_idx": 1, "formed_idx": 3,
         "sweep_index": 2, "pin_bar": True}) is not None
    assert RT._restored_trap(
        {"direction": 1, "level": 4000, "extreme": 3990,
         "swing_idx": 1, "break_idx": 3, "deadline": 6,
         "Level": 40}) is None
    assert VR._restored_spike(
        {"direction": 1, "spike_idx": 3, "extreme": 3990,
         "mid": 4000, "expiry": 6, "Mid": 40}) is None
    assert QM._Pivot.from_dict(
        {"index": 3, "price": 4000, "side": 1,
         "Price": 40}) is None


# -- fib / owner_method / range foreign + huge ----------------

def test_fib_foreign_gap_excursions_session():
    trig = Trigger("k", 50, 1, 4000.0, 3990.0, 4020.0)
    h = np.full(200, 4002.0)
    l = np.full(200, 3998.0)
    c = np.full(200, 4000.0)
    o = np.full(200, 4000.0)
    o[51], l[51] = 40.0, 39.0
    assert FIB.simulate_ladder(h, l, c, trig, 4040,
                               open_=o) is None
    assert FIB.excursions(np.full(100, 40.0),
                          np.full(100, 39.0), trig, 60) == (0.0, 0.0)
    row = {"r": 1.0, "tgt_r": 1.0, "mae_r": 0.0, "mfe_r": 1.0,
           "session": "login code: " + TOK, "why": "stop"}
    assert FIB.variant_stats([row]) == {"n": 0}
    assert FIB.variant_stats(
        [{**row, "session": "asia"}])["n"] == 1


def test_owner_method_huge_stats_foreign_triggers():
    trig = Trigger("k", 50, 1, 4000.0, 3990.0, 4030.0)
    assert OM.simulate(frame(200), trig, spread=HUGE) is None
    assert OM.stats([{"r": HUGE}]) == {"n": 0}
    row = {"r": 1.0}
    assert OM.stats([row, row])["n"] == 1  # aliased twin
    assert OM.stats([{"r": 1.0}, {"r": 1.0}])["n"] == 2
    trigs, _ = OM.gen_triggers(frame(400, base=1.08),
                               frame(400, base=1.08, freq="5min"))
    assert trigs == []  # foreign-scale frames mint nothing


def test_range_attainable_and_sim_foreign():
    assert RR.attainable_r_to_target(
        entry_fill=4000, stop=3990, direction=1,
        target=40) == 0.0
    assert RR.attainable_r_to_target(
        entry_fill=4000, stop=3990, direction=1,
        target=4030) > 0
    df = frame(200)
    df.iloc[52, df.columns.get_loc("open")] = 40.0
    df.iloc[52, df.columns.get_loc("low")] = 39.0
    df.iloc[52, df.columns.get_loc("high")] = 41.0
    df.iloc[52, df.columns.get_loc("close")] = 40.0
    sig = NS(index=50, direction=1, invalidation=3990.0,
             atr=5.0, targets=[4020.0])
    assert RR.simulate_range_exit(df, sig,
                                  tp2_price=4040.0) is None


# -- fvg sims foreign / truncated -----------------------------

def test_fvg_limit_sim_foreign_gap():
    zone = FL.FVGZone(top=4002.0, bottom=3998.0, mid=4000.0,
                      direction=1, formed_idx=10, anchor_idx=9)
    n = 200
    o = np.full(n, 4000.0)
    h, l, c = o + 2, o - 2, o.copy()
    o[51], h[51], l[51], c[51] = 40.0, 41.0, 39.0, 40.0
    assert FL._simulate(zone, 50, o, h, l, c) is None
    assert FL._simulate_ladder(zone, 50, o, h, l, c) is None


def test_fvg_midline_sim_foreign_and_truncated():
    setup = FM.SleeveSetup(
        index=10, direction=1, mid=4000.0, stop=3990.0,
        risk=10.0, atr=5.0, choch_index=5, choch_level=3995.0,
        fvg_top=4004.0, fvg_bottom=3996.0, fvg_created_at=8)
    fill = FM.SleeveFill(setup=setup, fill_index=50,
                         entry=4000.0, same_bar_stop=False)
    df = frame(200)
    df.iloc[52, df.columns.get_loc("open")] = 40.0
    df.iloc[52, df.columns.get_loc("low")] = 39.0
    df.iloc[52, df.columns.get_loc("high")] = 41.0
    df.iloc[52, df.columns.get_loc("close")] = 40.0
    assert FM.simulate_ladder_trade(df, fill) is None
    # Truncated horizon: no timeout booking at data end.
    assert FM.simulate_ladder_trade(frame(60), fill) is None
    honest = FM.simulate_ladder_trade(frame(200), fill)
    assert honest is not None and honest[0].exit_reason == "timeout"


# -- trendline verdict geometry / huge ------------------------

def test_trendline_verdict_huge_and_incoherent(monkeypatch):
    states = [NS(atr=HUGE, close=4000.0)] * 50
    out = TR.trendline_verdict(frame(50), states)
    assert out["active_lines"] == []
    line = NS(direction=1, slope=999.0, anchor1_index=40,
              anchor1_price=4000.0, anchor2_index=10,
              anchor2_price=3990.0, touches=-3)
    monkeypatch.setattr(
        TR, "build_lines",
        lambda df, states, cfg, src: [
            NS(active=[line]) for _ in range(len(df))])
    monkeypatch.setattr(TR, "scan_retests",
                        lambda *a: [])
    out = TR.trendline_verdict(
        frame(50), [NS(atr=5.0, close=4000.0)] * 50)
    assert out["active_lines"] == []  # incoherent geometry
    honest = NS(direction=1, slope=0.5, anchor1_index=10,
                anchor1_price=3990.0, anchor2_index=30,
                anchor2_price=4000.0, touches=3)
    monkeypatch.setattr(
        TR, "build_lines",
        lambda df, states, cfg, src: [
            NS(active=[honest]) for _ in range(len(df))])
    out = TR.trendline_verdict(
        frame(50), [NS(atr=5.0, close=4000.0)] * 50)
    assert out["n_lines"] == 1


# -- situation snapshots: secret synonyms / nested / encoded -

@pytest.mark.parametrize("snap", [
    {"login_code": TOK},
    {"data": {"one_time_code": TOK}},
    {"items": [{"recovery_code": TOK}]},
    {"note": "login code: " + TOK},
    {"note": "card number: " + TOK},
    {"note": _b64(_b64(_b64(SK)))},
    {"authvalue": TOK},
    {"Direction": -1, "direction": 1, "login_code": TOK},
])
def test_situation_secret_refused(snap):
    for cls in (MR.MeanReversionExtensionFadePlaybook,
                TM.TrendImpulsePullbackPlaybook,
                VE.VolExpansionEscapePlaybook):
        pb = cls()
        pb.set_situation(snap)
        assert pb._situation is None
        assert TOK not in repr(pb._situation)


def test_situation_honest_facts_survive():
    snap = {"direction": 1, "sweep_index": 3,
            "session_asia": True, "pin_bar": True,
            "session": "asia", "pinned": True,
            "keyboard": "qwerty", "author": "peace"}
    for cls in (MR.MeanReversionExtensionFadePlaybook,
                TM.TrendImpulsePullbackPlaybook,
                VE.VolExpansionEscapePlaybook):
        pb = cls()
        pb.set_situation(dict(snap))
        assert pb._situation == snap


# -- breadth / sequence secret tags + jitter twins ------------

def test_breadth_and_sequence_secret_kind_and_jitter():
    out = SB.run_trades(frame(300),
                        [(10, 1, 3990, "login code: " + TOK)])
    assert out["n"] == 0
    out = SB.run_trades(frame(300), [(10, 1, 3990, "kijun")])
    assert out["n"] == 1
    trigs = SC._dedupe_triggers(
        [Trigger("login code: " + TOK, 50, 1, 4000, 3990, 4030),
         Trigger("k", 50, 1, 4000, 3990, 4030),
         Trigger("k2", 50, 1, 4000.01, 3990.01, 4030.01)], 300)
    assert len(trigs) == 1 and trigs[0].kind == "k"


def test_registry_still_139():
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
