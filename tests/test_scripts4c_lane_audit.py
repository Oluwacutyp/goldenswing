"""Scripts4 slice-B audit: degenerate research/replay inputs must
not fabricate R, pass wire floors, or delete outside a replay tmpdir.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

NAN = float("nan")
INF = float("inf")


# ---------------------------------------------------------------- wipe
def test_wipe_refuses_symlink_and_plain_dir(tmp_path):
    from replay_checkpoint import wipe_tmpdir
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("important")
    link = tmp_path / "linktmp"
    link.symlink_to(victim, target_is_directory=True)
    with pytest.raises(ValueError):
        wipe_tmpdir(link)
    assert (victim / "keep.txt").exists()
    # plain dir outside system temp, unknown file, no marker
    plain = Path.home() / "workspace" / "gs-scripts4-verify" / "scratch" / "plain_wipe_check"
    plain.mkdir(parents=True, exist_ok=True)
    (plain / "a.txt").write_text("x")
    with pytest.raises(ValueError):
        wipe_tmpdir(plain)
    assert (plain / "a.txt").exists()
    (plain / "a.txt").unlink()
    plain.rmdir()


def test_wipe_refuses_root_home_repo_cwd():
    # Predicate only: never call wipe on a real root/home/repo path
    # in a test, even expecting refusal (pre-fix code would obey).
    from replay_checkpoint import _wipe_refusal
    for p in (Path("/"), Path.home(), REPO, Path.cwd(),
              Path.home().parent):
        assert _wipe_refusal(p), p


def test_wipe_marker_dir_and_tmp_path_ok(tmp_path):
    from replay_checkpoint import prepare_tmpdir, wipe_tmpdir
    d = tmp_path / "anything"
    prepare_tmpdir(d)
    (d / "stale.csv").write_text("x")
    wipe_tmpdir(d)
    assert not (d / "stale.csv").exists()
    assert list(d.iterdir()) == []
    # CLI re-claims the marker after wipe so a rerun may wipe again
    prepare_tmpdir(d)
    (d / "stale2.csv").write_text("x")
    wipe_tmpdir(d)
    assert not (d / "stale2.csv").exists()


def test_clean_state_same_guard(tmp_path):
    from family_binding_probe import _clean_state
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "mt5_journal.jsonl").write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(victim, target_is_directory=True)
    with pytest.raises(ValueError):
        _clean_state(link)
    assert (victim / "mt5_journal.jsonl").exists()


# ---------------------------------------------------------------- CLI
@pytest.mark.parametrize("modname,extra", [
    ("funnel_seam_replay", ["--tmpdir", "X", "--out", "Y"]),
    ("store_trigger_replay", []),
    ("refusal_split_replay", []),
    ("family_binding_probe", []),
])
@pytest.mark.parametrize("bad", [
    ["--days", "0"], ["--days", "-3"], ["--frame-bars", "0"],
    ["--frame-bars", "-5"], ["--frame-bars", "50"],
])
def test_cli_degenerate_days_frame_exit2_before_mkdir(
        monkeypatch, tmp_path, modname, extra, bad):
    mod = __import__(modname)
    tmpdir = tmp_path / "replay_tmp"
    argv = [modname, *bad]
    if "--tmpdir" in extra:
        argv += ["--tmpdir", str(tmpdir), "--out", str(tmp_path / "o.json")]
    elif True:
        argv += ["--tmpdir", str(tmpdir)]
    monkeypatch.setattr(sys, "argv", argv)
    assert mod.main() == 2
    assert not tmpdir.exists()


def test_cli_funnel_max_steps_and_start(monkeypatch, tmp_path):
    import funnel_seam_replay as mod
    for bad in (["--max-steps", "-1"], ["--start", "not-a-date"],
                ["--start", "2999-01-01"]):
        tmpdir = tmp_path / "replay_tmp"
        monkeypatch.setattr(sys, "argv", [
            "funnel", *bad, "--tmpdir", str(tmpdir),
            "--out", str(tmp_path / "o.json")])
        assert mod.main() == 2
        assert not tmpdir.exists()


@pytest.mark.parametrize("modname", ["store_trigger_replay",
                                     "refusal_split_replay"])
def test_cli_bad_start_exit2(monkeypatch, tmp_path, modname):
    mod = __import__(modname)
    tmpdir = tmp_path / "replay_tmp"
    monkeypatch.setattr(sys, "argv", [
        modname, "--start", "garbage", "--tmpdir", str(tmpdir)])
    assert mod.main() == 2
    assert not tmpdir.exists()


# ---------------------------------------------------------------- summ
SUMM_MODS = [
    ("hierarchy_variants", "summ"), ("families_hier_variants", "summ"),
    ("geometry_variants", "_summ"), ("invfloor_variants", "_summ"),
    ("paul_setups_variants", "summ"),
    ("playbook_quality_variants", "summ"),
    ("qmlevels_hier_variants", "summ"), ("roster_hier_variants", "summ"),
    ("weakest_variants", "summ"), ("funnel_seam_expectancy", "_summ"),
    ("playbook_quality_audit", "_summ"),
]


@pytest.mark.parametrize("modname,fn", SUMM_MODS)
def test_summ_finite_only(modname, fn):
    summ = getattr(__import__(modname), fn)
    out = summ([INF] + [0.1] * 29)
    assert out["n"] == 29 and out["nonfinite"] == 1
    json.dumps(out, allow_nan=False)
    out = summ([1.0, -0.5, NAN] * 10)
    assert out["n"] == 20 and out["nonfinite"] == 10
    json.dumps(out, allow_nan=False)
    out = summ([True, "1.5", -1.0, None])
    assert out["n"] == 1 and out["nonfinite"] == 2
    assert out["censored"] == 1
    assert summ([])["n"] == 0
    assert summ([NAN, INF])["n"] == 0


def test_summ_pf_none_no_losses():
    from hierarchy_variants import summ
    assert summ([0.0] * 30)["pf"] is None
    assert summ([1.0] * 30)["pf"] is None


def test_stats_copies_finite():
    from candles_replay import stats as cstats
    ts = pd.Timestamp("2026-01-01")
    out = cstats([(0, 0.0, ts), (1, 0.0, ts + pd.Timedelta(days=1))])
    assert out["pf"] is None
    out = cstats([(0, 1.0, ts), (1, NAN, ts), (2, True, ts), (3, -1.0, ts)])
    assert out["n"] == 2 and out["nonfinite"] == 2
    json.dumps(out, allow_nan=False)

    from sweep_reclaim_replay import stats as sw
    out = sw([1.0, -0.5, NAN, True, "1.5"])
    assert out["n"] == 2 and out["nonfinite"] == 3
    assert sw([0.0, 0.0])["pf"] is None

    from macd_momentum_replay import cells
    out = cells([{"r_net": 1.0}, {"r_net": NAN}, {"r_net": INF}])
    assert out["n"] == 1 and out["nonfinite"] == 2 and out["pf"] is None
    json.dumps(out, allow_nan=False)

    from floor_repair_replay import summarize
    out = summarize([1.0, NAN, -1.0, None])
    assert out["n"] == 2 and out["nonfinite"] == 1
    assert summarize([0.0])["pf"] is None

    from owner_method_variants import stats as ostats
    out = ostats([(ts, 1.0), (ts, NAN), (ts, -1.0)])
    assert out["n"] == 2 and out["nonfinite"] == 1

    from qm_validity_replay import stats as qv
    tr = [{"touch": 5, "exit": 6, "r": NAN, "wait_retrace": 1,
           "wait_pattern": 1, "hold": 1, "reason": "x"}]
    out = qv(tr, 0)
    assert out["all"]["n"] == 0 and out["all"]["nonfinite"] == 1
    out = qv(tr, -10)
    assert out["all"]["n"] == 0


def test_cut_profile_pf():
    from experiment_salvage import cut_profile
    mk = lambda r: NS(outcome=NS(r_net=r, exit_reason="x"))
    assert cut_profile([mk(0.0), mk(0.0)])["pf"] is None
    out = cut_profile([mk(NAN)])
    assert out["n"] == 0 and out["nonfinite"] == 1 and out["pf"] is None
    out = cut_profile([mk(INF), mk(-1.0)])
    assert out["n"] == 1 and out["nonfinite"] == 1
    json.dumps(out, allow_nan=False)


def test_costgate_verdict_nan_invalid():
    from experiment_costgate import verdict
    base = {"return_pct": 10.0, "pf": 1.5, "max_dd_pct": 5.0}
    assert verdict(base, {"return_pct": NAN, "pf": NAN,
                          "max_dd_pct": NAN})[0] == "INVALID"
    # pf None = no losses, comparable
    s, _ = verdict({**base, "pf": None},
                   {"return_pct": 12.0, "pf": None, "max_dd_pct": 5.0})
    assert s == "IMPROVES"


# ---------------------------------------------------------------- simulate
def _frames():
    m5 = NS(c=np.array([100., 101, 102, 103, 104]))
    m5.h = m5.c + 0.1
    m5.lo = m5.c - 0.1
    m5.end = np.array([f"2026-01-0{i}" for i in range(1, 6)],
                      dtype="datetime64[ns]")
    return {"M5": m5}


def test_simulate_m5_degenerate():
    from hierarchy_variants import simulate_m5
    fr = _frames()
    for args in [(0, 1, NAN, 99.0), (0, 1, 100.0, NAN), (0, 2, 100.0, 99.0),
                 (0, 0, 100.0, 99.0), (0, True, 100.0, 99.0),
                 (-3, 1, 100.0, 97.0), (99, 1, 100.0, 97.0),
                 (True, 1, 100.0, 97.0), (0, 1, "100", 99.0),
                 (0, 1, 100.0, 100.0), (0, 1, INF, 99.0)]:
        assert simulate_m5(fr, *args) == (None, None), args
    r, _ = simulate_m5(fr, 0, 1, 100.0, 97.0)
    assert r is not None and math.isfinite(r)


def test_simulate_target_degenerate():
    from deadcensus_variants import simulate_target
    fr = _frames()
    for args in [(0, 1, 100.0, 97.0, NAN), (99, 1, 100.0, 97.0, 104.5),
                 (-1, 1, 100.0, 97.0, 104.5), (0, 0, 100.0, 97.0, 104.5),
                 (0, 1, 100.0, 97.0, 99.0), (0, 1, NAN, 97.0, 104.5)]:
        assert simulate_target(fr, *args) == (None, None), args


@pytest.mark.parametrize("modname", ["weakest_variants",
                                     "playbook_quality_variants"])
def test_weakest_sim_degenerate(modname):
    sim = __import__(modname).simulate
    h = np.array([100., 101, 102, 103]); l = h - 1; c = h - 0.5
    bad = [
        (1, 100, 99, 99, -1.0, h, l, c, 0), (1, 100, 99, 99, NAN, h, l, c, 0),
        (2, 100, 99, 99, 1.5, h, l, c, 0), (NAN, 100, 99, 99, 1.5, h, l, c, 0),
        (True, 100, 99, 99, 1.5, h, l, c, 0),
        (1, 100, 97, 97, 1.5, h, l, c, -3), (1, 100, 97, 97, 1.5, h, l, c, 99),
        (1, NAN, 99, 99, 1.5, h, l, c, 0), (1, 100, NAN, 99, 1.5, h, l, c, 0),
        (1, 100, 99, NAN, 1.5, h, l, c, 0),
    ]
    for args in bad:
        assert sim(*args) is None, args
    assert sim(1, 100, 99, 99, 1.5, h, l, c, 0, max_hold=0) is None
    assert sim(1, 100, 99, 99, 1.5, h, l, c, 0, max_hold=-5) is None
    # timeout is censored None, counted by summ
    assert sim(1, 100, 90, 90, 1.5, h, l, c, 0) is None


def test_validity_outcome_degenerate():
    from validity_replay import outcome
    h1 = pd.DataFrame({"high": [101., 102, 103], "low": [99., 100, 101],
                       "close": [100., 101, 102]})
    for args in [(0, 1, 100.0, 100.0, 101.5), (0, 1, 100.0, NAN, 101.5),
                 (99, 1, 100.0, 99.0, 101.5), (-2, 1, 100.0, 99.0, 101.5),
                 (0, 0, 100.0, 99.0, 101.5), (0, 1, NAN, 99.0, 101.5),
                 (0, 1, 100.0, 99.0, NAN), (0, 1, 100.0, 101.0, 101.5)]:
        assert outcome(h1, *args) == (None, None), args


def test_candles_sim_degenerate():
    from candles_replay import simulate
    o = np.array([100., 100, 100]); h = np.array([100., 101, 102])
    l = np.array([100., 99, 100]); c = np.array([100., 100, 101])
    for args in [(0, 1, NAN), (0, 0, 2.0), (-2, 1, 2.0), (0, 2, 2.0),
                 (0, 1, INF), (True, 1, 2.0), (99, 1, 2.0)]:
        assert simulate(o, h, l, c, *args) is None, args


# ---------------------------------------------------------------- trap flags
COLS = ["trap_boost_long", "trap_boost_short", "bait_long", "bait_short",
        "lure_long", "lure_short", "sfp_bear_active", "sfp_bull_active",
        "beyond_bull", "beyond_bear", "ifvg_demand", "ifvg_supply",
        "fake_brk_dn", "fake_brk_up"]


def test_trap_flags_strict():
    from experiment_trapsalvage import _dir_flags as tf
    assert not any(tf(pd.Series({c: NAN for c in COLS}), 1).values())
    assert not any(tf(pd.Series({c: "false" for c in COLS}), 1).values())
    assert not any(tf(pd.Series({c: True for c in COLS}), 0).values())
    assert not any(tf(pd.Series({c: True for c in COLS}), NAN).values())
    assert tf(pd.Series({c: 1.0 for c in COLS}), 1)["boost"] is True
    assert tf(pd.Series({c: 2.0 for c in COLS}), 1)["boost"] is False
    from sleeves_heldout import _dir_flags as sf
    row = pd.Series({"trap_boost_long": NAN, "trap_boost_short": "true"})
    assert sf(row, 1) == {"boost": False, "oppose": False}


def test_trap_filter_out_of_range_dropped():
    from experiment_trapwalkforward import trap_filter
    trap = pd.DataFrame({c: [False, False] for c in COLS})
    cand = lambda i, d=1: NS(entry_index=i, direction=d)
    kept = trap_filter([cand(i) for i in (-1, 0, 1, 99)], "nobait", trap)
    assert [c.entry_index for c in kept] == [0, 1]
    kept = trap_filter([cand(0, 0), cand(0, NAN), cand(1)], "nobait", trap)
    assert [c.entry_index for c in kept] == [1]
    with pytest.raises((ValueError, KeyError)):
        trap_filter([cand(0)], "boost_onl", trap)


def test_subset_maps_negative_dropped_counted():
    from sleeves_heldout import trap_subset_map
    trap = pd.DataFrame({"trap_boost_long": [False, True],
                         "trap_boost_short": [False, False]})
    mk = lambda i: NS(entry_index=i, r_net=1.0,
                      signal=NS(direction=1))
    out = trap_subset_map([mk(-1), mk(99), mk(1)], trap)
    assert out["boost"]["n"] == 1
    assert out["dropped_out_of_range"] == 2


# ---------------------------------------------------------------- selection
def test_geometry_selection_none_nan_fail():
    import geometry_variants as g
    rows = [{"r": 1.0, "inv_x": 0.6, "tgt_x": None, "fric": None},
            {"r": 1.0, "inv_x": 0.6, "tgt_x": NAN, "fric": 0.05},
            {"r": 1.0, "inv_x": INF, "tgt_x": 2.0, "fric": 0.05},
            {"r": 1.0, "inv_x": 0.6, "tgt_x": 2.0, "fric": 0.05}]
    assert len(g._select_rows(rows, 0.5, 1.0)) == 1
    import invfloor_variants as iv
    assert len(iv._select_rows(rows, 0.5)) == 1


def test_net_r_bucket_nan_not_high():
    import playbook_quality_audit as pq
    assert pq._net_r_bucket(100.0, 1, NAN, 1.0) is None
    assert pq._net_r_bucket(100.0, 1, INF, 1.0) is None
    assert pq._net_r_bucket(100.0, 0, 102.0, 1.0) is None
    assert pq._net_r_bucket(100.0, 1, 102.0, NAN) is None
    assert pq._net_r_bucket(100.0, 1, 102.0, 1.0) == "high_r"
    import funnel_seam_expectancy as fe
    assert fe._net_r_bucket(100.0, 1, NAN, 1.0) is None


# ---------------------------------------------------------------- executor/feed
def _req(**kw):
    base = {"volume": 0.01, "order_kind": "market", "alert_id": "a", "targets": [],
                "symbol": "XAUUSD", "direction": 1, "entry_ref": 100.0,
                "order_price": 100.0, "stop_loss": 99.0, "take_profit": 101.0,
                "magic": 1}
    base.update(kw)
    return NS(**base)


def test_fake_executor_degenerate():
    from family_binding_probe import _FakeExecutor
    ex = _FakeExecutor()
    for kw in ({"volume": -1.0}, {"volume": NAN}, {"volume": 0},
               {"stop_loss": NAN}, {"take_profit": INF},
               {"order_kind": "limt"}, {"direction": 0},
               {"direction": True}, {"entry_ref": NAN, "order_price": NAN}):
        r = ex.place_order(_req(**kw))
        assert not r.ok, kw
    assert ex.positions() == [] and ex.pending_orders() == []
    r = ex.place_order(_req())
    assert r.ok
    t = ex.positions()[0].ticket
    assert not ex.close_position(424242).ok
    assert not ex.modify_sl(424242, 1.0).ok
    assert not ex.cancel_pending(424242).ok
    assert not ex.modify_sl(t, NAN).ok
    assert not ex.close_position(t, volume=-5.0).ok
    assert ex.positions()[0].volume == 0.01
    assert ex.broker_step(NAN, NAN) == ([], [])
    assert len(ex.positions()) == 1
    assert ex.close_position(t).ok


def test_replay_feed_margin():
    from store_trigger_replay import _ReplayFeed
    feed = _ReplayFeed({})
    for kw in ({"volume": -1, "price": 100, "direction": 1},
               {"volume": NAN, "price": 100, "direction": 1},
               {"volume": 0.01, "price": NAN, "direction": 1},
               {"volume": 0.01, "price": 100, "direction": 0}):
        m = feed.order_margin(**kw)
        assert m == INF, kw
    assert feed.order_margin(volume=0.01, price=100, direction=1) > 0


# ---------------------------------------------------------------- gate/risk
def test_gate_ece_auc_degenerate():
    from gate_evaluation import _auc, _ece
    assert _ece(np.array([0.9, 0.1]), np.array([0., 1.]), n_bins=0) is None
    assert _ece(np.array([0.9, 0.1]), np.array([0., 1.]), n_bins=-3) is None
    assert _ece(np.array([NAN]), np.array([1.])) is None
    assert _ece(np.array([2.0]), np.array([0.])) is None
    assert _ece(np.array([0.5]), np.array([2.])) is None
    assert _ece(np.array([0.9, 0.1]), np.array([1., 0.])) is not None
    assert _auc(np.array([0., 1., 0, 1]), np.array([NAN] * 4)) is None
    assert _auc(np.array([0., 1., 0, 1]),
                np.array([INF, INF, 0., 0.])) is None
    assert _auc(np.array([0., 2., 0, 2]),
                np.array([0.1, 0.9, 0.2, 0.8])) is None


def test_load_tick_spreads_filters(tmp_path):
    from gate_evaluation import _load_tick_spreads
    p = tmp_path / "ticks.csv"
    p.write_text("time,spread\n2026-10-14T00:00:00Z,-5\n"
                 "2026-10-14T00:30:00Z,0.24\n"
                 "2026-10-14T01:00:00Z,NaN\n")
    s = _load_tick_spreads([p])
    assert len(s) == 1 and float(s.iloc[0]) == pytest.approx(0.24)
    assert len(_load_tick_spreads([tmp_path / "nope.csv"])) == 0


def test_risk_sizing_degenerate():
    from risk_sizing_sim import frac, kelly_fast
    hist = [1.6] * 45 + [-1.0] * 55
    for mult in (NAN, INF, -1, 0, True, "0.25"):
        v = kelly_fast(hist, mult=mult)
        assert math.isfinite(v) and 0 < v <= 0.02
    assert math.isfinite(kelly_fast([1.0] * 30 + [0.0] * 30))
    # Unreadable rows never vanish (size9c): NaN rows beside a
    # winning book floor the fraction, never leave the cap the
    # clean prefix minted; an all-bool book floors too, never
    # cold-starts above the floor.
    v = kelly_fast(hist + [NAN] * 50)
    assert v == 0.005 < kelly_fast(hist)
    assert kelly_fast([True] * 60) == 0.005
    for bad in ("flat_nan", "flat_inf", "flat_-100", "flat_0",
                "quarter_kelly_liev", "nope"):
        with pytest.raises(ValueError):
            frac(bad, hist, 1000, 1000, 0)
    assert frac("flat_1", hist, 1000, 1000, 0) == 0.01
    v = frac("dd_throttle", hist, NAN, 1000, 0)
    assert math.isfinite(v) and v <= kelly_fast(hist)
