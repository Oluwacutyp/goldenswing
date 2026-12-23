"""Round13 slice C audit (base f29cdb4).

Remaining/simulator/restore NEXT shapes beyond round12:
whole-bar foreign scale in common/strategy_breadth/narrative
simulators (not only the gap open), experiments/_guard exact
seam (huge-int crash, string/bool/subclass dress, generator
exhaustion, duplicate columns), auction/session ctx.df clock
phase unbound (M15 at :07 / H1 at :30 spacing-correct but
off-grid), narrative df.attrs stack trusted for DISTINCT
frames (M15 bars labelled H4 counted as the HTF leg and
overrode a threaded honest H4; the pinned same-frame alias
stays), restore duplicate normalized keys (case/zero-width/
bidi/fullwidth/confusable twins) and huge-int state,
qm_checklist foreign local window + subclass arrays +
secret/format tags, hierarchy cache df poison + volume-only
revision, earner bias-cache array aliasing, dedupe/run_trades
generator exhaustion, context_maps deeper arithmetic.
Honest shapes still emit / pass.  Scratch only.
"""
import json
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.experiments import _guard as G
from goldenswing.playbooks import base as B
from goldenswing.playbooks import common as C
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import narrative as N
from goldenswing.playbooks import qm_checklist as QC
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks import sequence_composition as SC
from goldenswing.playbooks import strategy_breadth as SB
from goldenswing.playbooks.live_band import frame_spacing_ok
from goldenswing.playbooks.owner_method import Trigger

HUGE = 10 ** 400
TOK = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002


def frame(n=300, base=4000.0, freq="15min",
          start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.full(n, float(base))
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 2, "low": c - 2,
         "close": c, "volume": 100.0}, index=idx)


class EvilFloat(float):
    def __float__(self):
        return 4000.0


class EvilInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


# -- common.simulate_exit: foreign-scale gap residual --------

@pytest.mark.parametrize("bar", [
    (40.0, 41.0, 39.0, 40.0),          # gap down foreign
    (40000.0, 40010.0, 39990.0, 40000.0),  # gap up foreign
    (4000.0, 4002.0, 39.0, 4000.0),    # foreign low only
    (4000.0, 40000.0, 3998.0, 4000.0),  # foreign high only
    (4000.0, 4002.0, 3998.0, 40.0),    # foreign close only
])
def test_common_simulate_exit_whole_bar_foreign(bar):
    n = 100
    o = np.full(n, 4000.0)
    h, low, c = o + 2, o - 2, o.copy()
    o[51], h[51], low[51], c[51] = bar
    assert C.simulate_exit(
        1, 4000, 3990, 3995, 4015, o, h, low, c, 50) is None
    assert C.simulate_exit(
        -1, 4000, 4010, 4005, 3985, o, h, low, c, 50) is None


def test_common_simulate_exit_honest_and_truncated():
    n = 100
    o = np.full(n, 4000.0)
    h, low, c = o + 2, o - 2, o.copy()
    o[51], h[51], low[51], c[51] = 3995, 3996, 3988, 3992
    out = C.simulate_exit(1, 4000, 3990, 3995, 4015,
                          o, h, low, c, 50)
    assert out is not None and out[2] == "stop" and out[0] < 0
    # Truncated horizon stays unmeasured, never booked.
    assert C.simulate_exit(
        1, 4000, 3990, 3995, 4015,
        np.full(n, 4000.0), np.full(n, 4002.0),
        np.full(n, 3998.0), np.full(n, 4000.0),
        90, max_hold=48) is None
    # Honest gap through stop at gold scale still fills at open.
    o2 = np.full(n, 4000.0)
    h2, l2, c2 = o2 + 2, o2 - 2, o2.copy()
    o2[51], h2[51], l2[51], c2[51] = 3980, 3982, 3978, 3980
    out = C.simulate_exit(1, 4000, 3990, 3995, 4015,
                          o2, h2, l2, c2, 50)
    assert out is not None and out[0] == pytest.approx(
        -2.024, abs=1e-9)


# -- strategy_breadth simulator / run_trades / clock phase ---

@pytest.mark.parametrize("bar", [
    (4000.0, 4002.0, 39.0, 4000.0),
    (4000.0, 40000.0, 3998.0, 4000.0),
    (40.0, 41.0, 39.0, 40.0),
])
def test_breadth_simulate_whole_bar_foreign(bar):
    df = frame(200)
    df.iloc[51, [1, 2, 3, 4]] = bar
    assert SB.simulate(df, 50, 1, 3990) is None
    assert SB.simulate(df, 50, -1, 4010) is None


def test_breadth_simulate_honest_truncated():
    df = frame(200)
    df.iloc[51, [1, 2, 3, 4]] = (3995, 3996, 3988, 3992)
    assert SB.simulate(df, 50, 1, 3990) < 0
    assert SB.simulate(frame(60), 50, 1, 3990,
                       timeout=96) is None


def test_breadth_run_trades_generator_and_alias():
    df = frame(200)
    # A generator is exhausted by its first reader: absent,
    # never a one-shot roster that reads empty on re-run.
    gen = ((10, 1, 3990, "kijun") for _ in range(2))
    assert SB.run_trades(df, gen)["n"] == 0
    assert SB.run_trades(
        df, [(10, 1, 3990, "kijun")])["n"] == 1
    # Dict/str rosters are not trade lists.
    assert SB.run_trades(df, {10: (1, 3990)})["n"] == 0
    assert SB.run_trades(df, "kijun")["n"] == 0
    # Duplicate/jitter twin still one trade.
    assert SB.run_trades(
        df, [(10, 1, 3990, "kijun"),
             (10, 1, 3990.01, "kijun2")])["n"] == 1


def test_clock_phase_unbound_refused():
    # Spacing-correct but off-grid: not the labelled clock.
    assert not frame_spacing_ok(
        frame(100, start="2026-01-05 00:07"), 15)
    assert not frame_spacing_ok(
        frame(100, freq="1h", start="2026-01-05 00:30"), 60)
    assert not frame_spacing_ok(
        frame(100, start="2026-01-05 00:00:30"), 15)
    assert frame_spacing_ok(frame(100), 15)
    assert frame_spacing_ok(frame(100, freq="1h"), 60)
    # Close-stamped bars stay on grid.
    assert frame_spacing_ok(
        frame(100, start="2026-01-05 00:15"), 15)
    # H4/D1 phase is server-tz dependent: spacing only.
    assert frame_spacing_ok(
        frame(100, freq="4h", start="2026-01-05 01:00"), 240)
    # Breadth frame gate binds phase too (<= H1).
    assert not SB._frame_ok(
        frame(100, start="2026-01-05 00:07"), "M15")
    assert SB._frame_ok(frame(100), "M15")
    assert SB._frame_ok(
        frame(100, freq="4h", start="2026-01-05 01:00"), "H4")


def test_auction_session_formation_phase():
    from goldenswing.playbooks.auction_value import AuctionValueAcceptancePlaybook
    from goldenswing.playbooks.session_range import SessionOpeningBreakoutPlaybook
    for cls in (AuctionValueAcceptancePlaybook,
                SessionOpeningBreakoutPlaybook):
        pb = cls()
        pb.set_formation(
            frame(100, freq="1h",
                  start="2026-01-05 00:30"), "H1")
        assert pb._formation_frame is None
        pb.set_formation(frame(100, freq="1h"), "H1")
        assert pb._formation_frame is not None
        # ctx.df off-grid trigger clock mints nothing.
        assert pb.candidates(NS(
            df=frame(200, start="2026-01-05 00:07"))) == []
        assert pb.pending_state(
            frame(200, start="2026-01-05 00:07")) is None


# -- experiments/_guard exact seam ---------------------------

@pytest.mark.parametrize("bad", [
    HUGE, "4000", b"4000", True, EvilFloat(-5.0),
    "NaN", "Infinity", float("nan"), float("inf"),
])
def test_guard_fin_pos_exact(bad):
    assert G.fin(bad) is None
    assert G.pos(bad) is None


def test_guard_fin_honest():
    assert G.fin(4000.0) == 4000.0
    assert G.fin(np.float64(2.5)) == 2.5
    assert G.pos(5) == 5.0
    assert G.pos(-5) is None
    assert G.dir_ok(1) and G.dir_ok(-1)
    assert not G.dir_ok(EvilInt(2))
    assert not G.dir_ok(True)
    assert G.idx_ok(3, 10) and not G.idx_ok(EvilInt(999), 10)
    assert not G.idx_ok(3, HUGE)


def test_guard_clean_rs_pf_containers():
    assert G.clean_rs([1.0, -1.0, HUGE, "2"]) == [1.0, -1.0]
    assert G.clean_rs("12") == []
    assert G.clean_rs({1.0: 2}) == []
    assert G.clean_rs(x for x in [1.0]) == []
    assert np.isnan(G.pf([HUGE, -1.0])) or G.pf([HUGE, -1.0]) == 0.0
    assert np.isnan(G.pf([HUGE]))
    assert G.pf([2.0, -1.0]) == 2.0


def test_guard_atr_array_and_bar_arrays():
    out = G.atr_array([NS(atr=5.0), NS(atr=HUGE),
                       NS(atr="5")], 3)
    assert out[0] == 5.0 and np.isnan(out[1]) \
        and np.isnan(out[2])
    assert np.isnan(G.atr_array(
        (NS(atr=5.0) for _ in range(3)), 3)).all()
    assert len(G.atr_array([NS(atr=5.0)], HUGE)) == 0
    assert len(G.atr_array([NS(atr=5.0)], -1)) == 0
    good = frame(10)
    arrays = G.bar_arrays(good)
    assert arrays is not None and len(arrays[0]) == 10
    text = good.copy()
    text["open"] = ["4000"] * 10
    assert G.bar_arrays(text) is None
    dup = pd.DataFrame(
        [[4000.0, 40.0, 4002.0, 3998.0, 4000.0]] * 3,
        columns=["open", "open", "high", "low", "close"])
    assert G.bar_arrays(dup) is None
    assert G.bar_arrays({"open": [4000.0]}) is None
    o = np.full(10, 4000.0)
    assert G.bar_finite(o, o + 2, o - 2, o, 3)
    assert not G.bar_finite(o, o + 2, o - 2, o, EvilInt(999))


# -- narrative attrs stack + ladder simulator ----------------

def test_narrative_attached_distinct_mislabelled():
    h1 = frame(100, freq="1h")
    h4 = frame(100, freq="4h")
    m15 = frame(100, freq="15min")
    df = frame(100, freq="1h")
    df.attrs["frames"] = {"H1": h1, "H4": m15, "M15": m15}
    frames = N._frames_from(df)
    assert "H4" not in frames  # M15 bars are not an HTF leg
    assert N._is_degraded(frames=frames)
    assert N._is_degraded(df=df)
    # Attached mislabelled leg never overrides threaded H4.
    df2 = frame(100, freq="1h")
    df2.attrs["frames"] = {"H4": m15}
    frames = N._frames_from(
        df2, threaded={"H4": h4, "H1": h1})
    assert frames["H4"].equals(h4)  # deep-copied (13b)
    assert not frames["H4"].equals(m15)
    # Honest distinct stack stands.
    df3 = frame(100, freq="1h")
    df3.attrs["frames"] = {"H1": h1, "H4": h4, "M15": m15}
    assert sorted(N._frames_from(df3)) == ["H1", "H4", "M15"]
    # Pinned producer contract: the df itself aliased under
    # several labels (roster test shape) still stands.
    df4 = frame(100, freq="1h")
    df4.attrs["frames"] = {"H1": df4, "H4": df4, "M15": df4}
    assert sorted(N._frames_from(df4)) == ["H1", "H4", "M15"]
    assert not N._is_degraded(df=df4)
    # Alias by content through EngineContext-style copy and
    # live_signal-style prefix slice still stands.
    copied = df4.copy(deep=True)
    assert sorted(N._frames_from(copied)) == ["H1", "H4", "M15"]
    assert sorted(N._frames_from(df4.iloc[:10])) == [
        "H1", "H4", "M15"]


def test_narrative_ladder_foreign_gap():
    df = frame(200, freq="1h")
    sig = NS(index=50, direction=1, invalidation=3990.0,
             targets=[4010.0, 4020.0, 4030.0])
    honest = N._simulate_state5_ladder(df, sig)
    assert honest is not None
    for bar in [(40.0, 41.0, 39.0, 40.0),
                (40000.0, 40010.0, 39990.0, 40000.0),
                (4000.0, 4002.0, 39.0, 4000.0)]:
        bad = frame(200, freq="1h")
        bad.iloc[52, [1, 2, 3, 4]] = bar
        assert N._simulate_state5_ladder(bad, sig) is None
    # Truncated horizon unmeasured.
    assert N._simulate_state5_ladder(
        frame(60, freq="1h"), sig) is None


# -- restore: duplicate normalized keys / huge int -----------

@pytest.mark.parametrize("state", [
    {"processed": 5, "Processed": 9},
    {"processed": 5, "processed\u200b": 9},
    {"processed": 5, "\u202eprocessed": 9},
    {"processed": 5, "ｐｒｏｃｅｓｓｅｄ": 9},
    {"processed": 5, "pr\u043ecessed": 9},
    {"pending": [{"level": 4000, "Level": 40}]},
    {"processed": 5, "x": HUGE},
    {"processed": HUGE},
])
def test_state_facts_twin_and_huge_refused(state):
    assert not B._state_facts_ok(state)


def test_state_facts_honest_survive():
    assert B._state_facts_ok({"processed": 5})
    assert B._state_facts_ok(
        {"pending": [{"level": 4000.0, "direction": 1}],
         "block_high": float("inf"),
         "block_low": float("-inf"),
         "time_s": 1767225600,
         "sweep_index": 3, "session_asia": True,
         "pin_bar": True})
    from goldenswing.playbooks.auction_value import AuctionValueAcceptancePlaybook
    pb = AuctionValueAcceptancePlaybook()
    pb.import_state({"processed": 5, "Processed": 9})
    assert pb._processed == -1  # contradictory cursor resets
    pb.import_state({"processed": 5})
    assert pb._processed == 5
    assert pb.export_state() == {"processed": 5}


# -- qm_checklist foreign window / subclass / tags -----------

def _qc_arrays():
    return [np.full(100, 4000.0), np.full(100, 4002.0),
            np.full(100, 3998.0), np.full(100, 4000.0)]


def _qc_touch(**over):
    base = {"direction": 1, "touch_index": 50,
            "break_index": 40, "tags": ["sweep_head"],
            "qm_level": 4000, "target_r": 2.0, "p2_index": 20}
    base.update(over)
    return NS(**base)


def test_qm_checklist_foreign_window_abstains():
    arr = _qc_arrays()
    assert QC.checklist_evidence(
        _qc_touch(), *arr)["conviction"] != 0.0
    # Foreign touch bar + matching foreign level beside gold.
    bad = [a.copy() for a in arr]
    bad[0][50], bad[1][50] = 40.0, 41.0
    bad[2][50], bad[3][50] = 39.0, 40.0
    assert QC.checklist_evidence(
        _qc_touch(qm_level=40), *bad)["conviction"] == 0.0
    # Foreign bar inside the evidence window.
    bad2 = [a.copy() for a in arr]
    bad2[2][45] = 39.0
    assert QC.checklist_evidence(
        _qc_touch(), *bad2)["conviction"] == 0.0
    # Subclass/generator arrays are not price evidence.
    sub = np.ndarray(shape=(100,), buffer=np.full(100, 4000.0),
                     dtype=float)
    evil = type("E", (np.ndarray,), {})(shape=(100,),
                                        buffer=np.full(
                                            100, 4000.0),
                                        dtype=float)
    assert QC.checklist_evidence(
        _qc_touch(), evil, *arr[1:])["conviction"] == 0.0
    assert QC.checklist_evidence(
        _qc_touch(),
        *((x for x in a) for a in arr))["conviction"] == 0.0
    assert sub.shape == (100,)


def test_qm_checklist_secret_format_tags_abstain():
    arr = _qc_arrays()
    for tags in (["sweep_head", "login code: " + TOK],
                 ["sweep_head", "sweep\u200b_head"],
                 ["sweep_head", "\u202esweep_head"]):
        assert QC.checklist_evidence(
            _qc_touch(tags=tags), *arr)["conviction"] == 0.0


# -- hierarchy cache poison / volume revision ----------------

def test_hierarchy_cache_df_poison_and_volume():
    H._PREP_CACHE.clear()
    df = H._norm(frame(300))
    f = H._prep_frame("M15", df)
    assert H._prep_frame("M15", H._norm(frame(300))) is f
    f.df.iloc[10, f.df.columns.get_loc("close")] = 9999.0
    f2 = H._prep_frame("M15", H._norm(frame(300)))
    assert float(f2.df["close"].iloc[10]) == 4000.0
    assert float(f2.c[10]) == 4000.0
    assert H._frame_sound(f2, "M15")
    # Volume-only revision is a different frame content.
    revised = frame(300)
    revised["volume"] = 999.0
    f3 = H._prep_frame("M15", H._norm(revised))
    assert float(f3.df["volume"].iloc[0]) == 999.0


def test_earner_bias_cache_arrays_frozen():
    idx = pd.date_range("2026-01-05", periods=300,
                        freq="4h", tz="UTC")
    c = np.linspace(4000.0, 4100.0, 300)
    df = pd.DataFrame(
        {"time": idx, "open": c, "high": c + 2, "low": c - 2,
         "close": c, "volume": 100.0}, index=idx)
    prep = RE._bias_prep("H4", df)
    assert prep is not None
    with pytest.raises(ValueError):
        prep[2][-1] = 1.0
    with pytest.raises(ValueError):
        prep[3][-1] = 99999.0
    again = RE._bias_prep("H4", df)
    assert again[2][-1] == 4100.0


# -- dedupe generator exhaustion -----------------------------

def test_dedupe_generator_and_dict_absent():
    trig = Trigger("k", 50, 1, 4000, 3990, 4030)
    assert SC._dedupe_triggers(
        (t for t in [trig]), 300) == []
    assert SC._dedupe_triggers({"k": trig}, 300) == []
    assert len(SC._dedupe_triggers([trig, trig], 300)) == 1


# -- context_maps deeper arithmetic --------------------------

def test_context_maps_deeper_arithmetic():
    raw = (Path(__file__).parent.parent / "goldenswing"
           / "playbooks" / "context_maps.json").read_text()

    def hook(pairs):
        keys = [k for k, _ in pairs]
        assert len(keys) == len(set(keys)), "duplicate key"
        return dict(pairs)

    data = json.loads(raw, object_pairs_hook=hook)
    for entry in data.values():
        for cats in entry["map"].values():
            total = sum(c["total_r"] for c in cats.values())
            assert abs(total / entry["n_trades"]
                       - entry["overall_avg_r"]) < 1e-9
            for c in cats.values():
                halves = (
                    (c["half1_avg_r"] or 0.0) * c["half1_n"]
                    + (c["half2_avg_r"] or 0.0) * c["half2_n"])
                assert abs(halves - c["total_r"]) < 1e-6
                assert (c["half1_avg_r"] is None) == (
                    c["half1_n"] == 0)
                assert (c["half2_avg_r"] is None) == (
                    c["half2_n"] == 0)
        for key, bonus in entry["hunting_ground"][
                "bonuses"].items():
            dim, _, cat = key.partition(":")
            cell = entry["map"][dim][cat]
            assert bonus > 0 and cell["avg_r"] > \
                entry["overall_avg_r"]
        for key in entry["hunting_ground"]["excluded"]:
            dim, _, cat = key.partition(":")
            assert entry["map"][dim][cat]["avg_r"] < 0


def test_registry_still_139():
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
