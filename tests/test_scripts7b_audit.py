"""Scripts round7 slice B audit: scripts/[h-p]*.py degenerate CLI.

Beyond round6: argv abbreviation (--on/--ou/--hel), duplicate flags
last-wins, --help swallowing junk, respelled numerics (1_0, unicode
digits, nan/inf/1e999 balances), lying float/str/dict subclasses in
the isinstance-era _finite_rs copies, huge-int OverflowError, thin
wire verdicts, zero-sample rc0 + report overwrite, hardlink/ancestor
write-through, out==input aliasing, secret leakage in error rows,
policy substring vocabulary, shuffled/future/symlinked inputs.
Destructive probes are tmp_path scratch only.
"""
from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace as NS

import pandas as pd
import pytest

HUGE = 10 ** 400


class LyingFloat(float):
    """Stored -100, claimed +5 via __float__."""
    def __new__(cls):
        return super().__new__(cls, -100.0)

    def __float__(self):
        return 5.0


class LyingStr(str):
    pass


def _exit2(fn):
    with pytest.raises(SystemExit) as exc:
        fn()
    assert exc.value.code == 2


# ---------------------------------------------------------- argv shape
@pytest.mark.parametrize("modname", [
    "macd_momentum_replay", "patterns_replay", "patterns_mtf_replay",
    "ob_definitions_replay", "ob_liquidity_replay",
    "playbook_quality_variants", "paper_report",
])
def test_help_abbreviation_and_help_plus_junk_refused(modname):
    mod = __import__(modname)
    _exit2(lambda: mod.main(["--hel"]))
    _exit2(lambda: mod.main(["--help", "junk"]))
    _exit2(lambda: mod.main(["--help", "--help"]))


@pytest.mark.parametrize("modname", [
    "invfloor_variants", "owner_method_replay", "owner_shape_replay",
    "measure_context_maps", "playbook_quality_audit",
])
def test_out_abbreviation_and_duplicate_out_refused(modname, tmp_path):
    mod = __import__(modname)
    out = str(tmp_path / "o.json")
    _exit2(lambda: mod.main(["--ou", out]))
    _exit2(lambda: mod.main(["--out", out, "--out", out]))
    _exit2(lambda: mod.main(["--out=" + out, "--out", out]))


def test_install_duplicate_status_refused(monkeypatch):
    import install_gs_autostart as mod
    calls = []
    monkeypatch.setattr(mod, "status", lambda: calls.append(1) or 0)
    _exit2(lambda: mod.main(["--status", "--status"]))
    assert calls == []


def test_paper_live_abbrev_duplicate_and_junk_balance(monkeypatch):
    import paper_live as mod
    seen = {}

    class FakeRunner:
        def __init__(self, cfg):
            seen["cfg"] = cfg

        def run_paper_once(self, feed):
            return {}

        def run_paper_loop(self, feed, max_bars=None):
            return {}

    monkeypatch.setattr(mod, "LiveRunner", FakeRunner)
    monkeypatch.setattr(mod, "MultiOandaFeed", lambda cfg: object())
    _exit2(lambda: mod.main(["--on"]))            # --once by abbrev
    _exit2(lambda: mod.main(["--once", "--once"]))
    _exit2(lambda: mod.main(["--bal", "5", "--once"]))
    for bad in ("nan", "inf", "-5", "0", "1e999", "1_0", "٥",
                "1e308"):
        _exit2(lambda b=bad: mod.main(["--balance", b, "--once"]))
    for bad in ("1_0", "٥", "999999999999999999999"):
        _exit2(lambda b=bad: mod.main(["--max-bars", b, "--once"]))
    for bad in ("1e308", "1e-308", "1_0"):
        _exit2(lambda b=bad: mod.main(["--poll-seconds", b, "--once"]))


def test_paper_exness_abbrev_duplicate_poll_bounds(monkeypatch):
    import paper_live_exness as mod
    monkeypatch.setattr(mod, "build_runner", lambda: NS(
        run_paper_once=lambda *a, **k: {},
        run_paper_loop=lambda *a, **k: {}))
    monkeypatch.setattr(mod, "OandaFeed", lambda cfg: object())
    _exit2(lambda: mod.main(["--on"]))
    _exit2(lambda: mod.main(["--once", "--once"]))
    _exit2(lambda: mod.main(["--poll-seconds", "1e308", "--once"]))
    _exit2(lambda: mod.main(["--max-bars", "1_0", "--once"]))


def test_mtf12_abbrev_duplicate_refused(monkeypatch):
    import paper_mtf12_shadow as mod
    monkeypatch.setattr(mod, "run_shadow", lambda **k: {"trades": 1})
    _exit2(lambda: mod.main(["--cs", "x.csv"]))
    _exit2(lambda: mod.main(["--csv", "x", "--csv", "y"]))
    _exit2(lambda: mod.main(
        ["--csv", "x", "--balance", "12", "--balance", "999"]))


def test_measure_evidence_abbrev_duplicate_strict_nums(monkeypatch,
                                                      tmp_path):
    import measure_evidence as mod
    monkeypatch.setattr(mod, "_load", lambda p: object())
    monkeypatch.setattr(mod, "measure", lambda *a, **k: {
        "samples": 1, "per_direction": {"1": {"wins": 1, "losses": 0}},
        "rows": []})
    base = ["--m5", "a", "--m15", "b"]
    assert mod.main([*base, "--win", "5"]) == 2
    assert mod.main([*base, "--window", "5", "--window", "6"]) == 2
    for flag, bad in (("--window", "1_0"), ("--step", "٥"),
                      ("--spread", "nan"), ("--spread", "1e999"),
                      ("--horizon-bars", "99999999999999999999")):
        assert mod.main([*base, flag, bad]) == 2


@pytest.mark.parametrize("modname", [
    "ob_breaker_hold", "paper_rehearsal", "owner_method_variants",
    "paul_setups_variants", "hierarchy_variants",
    "hierarchy2_variants", "indicator_variants",
    "indicator2_variants", "management_variants", "monday_open_sim",
])
def test_no_arg_mains_take_argv_and_refuse_junk(modname):
    mod = __import__(modname)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    _exit2(lambda: mod.main(["junk"]))
    _exit2(lambda: mod.main(["--help", "junk"]))


# ------------------------------------------------- lying / huge numbers
@pytest.mark.parametrize("modname,fn", [
    ("hierarchy_variants", "summ"), ("invfloor_variants", "_summ"),
    ("paul_setups_variants", "summ"),
    ("owner_method_variants", "stats"),
])
def test_summ_lying_float_and_huge_int(modname, fn):
    mod = __import__(modname)
    f = getattr(mod, fn)
    rows = [(pd.Timestamp("2026-01-01", tz="UTC"), LyingFloat())] \
        if fn == "stats" else [LyingFloat()]
    s = f(rows)
    assert s["n"] == 0 and s["nonfinite"] == 1
    rows = [(pd.Timestamp("2026-01-01", tz="UTC"), HUGE)] \
        if fn == "stats" else [HUGE]
    s = f(rows)  # OverflowError on float(HUGE) before
    assert s["n"] == 0
    json.dumps(s, allow_nan=False)


def test_owner_stats_capped_r_not_booked():
    import owner_method_variants as mod
    t = pd.Timestamp("2026-01-01", tz="UTC")
    s = mod.stats([(t, 1e308), (t, 1e308)])
    assert s["n"] == 0 and s["nonfinite"] == 2
    json.dumps(s, allow_nan=False)


def test_ob_summarize_r_cap_and_lying():
    import ob_breaker_hold as mod
    times = pd.date_range("2026-01-01", periods=4, freq="h").to_numpy()
    rows = [{"tested": True, "r_net": 1e308, "entry_bar": 0,
             "outcome": "target", "direction": 1, "mfe_r": 1.0,
             "mae_r": 0.0, "mfe_atr": 1.0, "mae_atr": 0.0,
             "risk_atr": 1.0}]
    out = mod.summarize(rows, times)
    json.dumps(out, allow_nan=False)
    assert out.get("exp_r") is None or abs(out["exp_r"]) <= 1e6
    rows[0]["r_net"] = LyingFloat()
    out = mod.summarize(rows, times)
    assert out.get("exp_r") is None


def test_macd_cells_lying_huge_duplicate():
    import macd_momentum_replay as mod
    trade = {"r_net": 1.0}
    cells = mod.cells([trade, trade, trade])
    assert cells["n"] == 1  # same object thrice is one trade
    assert mod.cells([{"r_net": LyingFloat()}])["n"] == 0
    assert mod.cells([{"r_net": HUGE}])["n"] == 0


def test_management_summarize_lying_huge():
    import management_variants as mod
    assert mod._summarize([LyingFloat()])["n"] == 0
    assert mod._summarize([HUGE])["n"] == 0
    s = mod._summarize([1e308, 1e308])
    json.dumps(s, allow_nan=False)
    assert s["exp"] is None or abs(s["exp"]) <= 1e6


def test_measure_context_overall_lying_huge():
    import measure_context_maps as mod
    assert mod._overall_avg_r([NS(r_net=LyingFloat())]) is None
    assert mod._overall_avg_r([NS(r_net=HUGE)]) is None
    assert mod._overall_avg_r([NS(r_net=1e308)]) is None


def test_hierarchy2_earners_lying():
    import hierarchy2_variants as mod
    shape = {"solo": {"n": 40, "exp": 0.1},
             "hier": {"n": 40, "exp": LyingFloat(), "h1": 0.5,
                      "h2": 0.5}}
    assert mod._earners(shape, ["solo", "hier"]) == []
    shape["hier"] = {"n": HUGE, "exp": 0.5, "h1": 0.5, "h2": 0.5}
    assert mod._earners(shape, ["solo", "hier"]) == []
    shape["solo"] = {"n": True, "exp": -1.0}
    shape["hier"] = {"n": 40, "exp": 0.5, "h1": 0.5, "h2": 0.5}
    assert mod._earners(shape, ["solo", "hier"]) == []


# ------------------------------------------------------- simulate edges
def test_simulate_m5_last_bar_and_absurd_geometry():
    import hierarchy_variants as mod
    import numpy as np
    fr = {"M5": NS(c=np.array([100.0, 100.0]), h=np.array([101.0] * 2),
                   lo=np.array([99.0] * 2),
                   end=np.array(["2026-01-01", "2026-01-01"],
                                dtype="datetime64[ns]"))}
    # Entry on the last (forming) bar minted a timeout R from air.
    assert mod.simulate_m5(fr, 1, 1, 100.0, 99.0) == (None, None)
    assert mod.simulate_m5(fr, 0, 1, 1e308, -1e308) == (None, None)
    fr["M5"].h = np.array([np.nan, np.nan])
    assert mod.simulate_m5(fr, 0, 1, 100.0, 99.0) == (None, None)


def test_ob_simulate_tiny_risk_and_nan_bars():
    import numpy as np
    import ob_breaker_hold as mod
    o = h = l = c = np.array([100.0, 100.0])
    atr = np.array([1.0, 1.0])
    sim = mod.simulate(o, h, l, c, atr, 0, 1, 100.0,
                       100.0 - 1e-308, 101.0)
    assert sim is None or abs(sim["r_net"]) <= 1e6
    bad = np.array([np.nan, np.nan])
    assert mod.simulate(bad, bad, bad, bad, atr, 0, 1, 100.0,
                        99.0, 101.5) is None


def test_ob_zone_test_forged_zone():
    import numpy as np
    import ob_breaker_hold as mod
    o = h = l = c = np.full(10, 100.0)
    atr = np.ones(10)
    for zone in (mod.Zone(0, 101.0, 99.0, 0, "ob", 0),
                 mod.Zone(2, 101.0, 99.0, 0, "ob", 0),
                 mod.Zone(1, 99.0, 101.0, 0, "ob", 0),   # inverted
                 mod.Zone(1, 101.0, 99.0, -5, "ob", 0),  # wrap
                 mod.Zone(1, float("nan"), 99.0, 0, "ob", 0)):
        out = mod.zone_test(o, h, l, c, atr, zone)
        assert out is None or not out.get("tested")


def test_management_policy_substring_vocab():
    import management_variants as mod
    H = L = C = [100.0] * 10
    atr = [1.0] * 10
    for policy in ("AB", "", "a", LyingStr("A"), " A"):
        with pytest.raises(ValueError):
            mod.simulate(policy, [(1, 1)], H, L, C, atr)
    # Forged entries: direction 0/2, negative index wrap, zero ATR.
    for entries, a in ([(1, 0)], atr), ([(1, 2)], atr), \
            ([(-1, 1)], atr), ([(1, 1)], [0.0] * 10), \
            ([(True, 1)], atr):
        with pytest.raises(ValueError):
            mod.simulate("A", entries, H, L, C, a)


def test_management_load_rows_forged_csv(tmp_path):
    import management_variants as mod
    cases = [
        # duplicate/respelled columns: DictReader last-wins / first
        "time,high,High,low,close\n2026-01-01,101,999,99,100\n",
        # shuffled timestamps silently accepted (lookahead)
        ("time,high,low,close\n2026-01-02,101,99,100\n"
         "2026-01-01,101,99,100\n"),
        # duplicate timestamps
        ("time,high,low,close\n2026-01-01,101,99,100\n"
         "2026-01-01,102,98,101\n"),
        # respelled number
        "time,high,low,close\n2026-01-01,1_01,99,100\n",
        # impossible open
        "time,open,high,low,close\n2026-01-01,500,101,99,100\n",
        # future bar
        "time,high,low,close\n2999-01-01,101,99,100\n",
    ]
    for i, text in enumerate(cases):
        p = tmp_path / f"c{i}.csv"
        p.write_text(text)
        with pytest.raises(ValueError):
            mod.load_rows(str(p))
    real = tmp_path / "real.csv"
    real.write_text("time,high,low,close\n2026-01-01,101,99,100\n")
    link = tmp_path / "link.csv"
    link.symlink_to(real)
    with pytest.raises(ValueError):
        mod.load_rows(str(link))


# ------------------------------------------------------------- inputs
def _evidence_csv(path, rows):
    path.write_text("ts,open,high,low,close\n" + "\n".join(rows) + "\n")


def test_measure_evidence_load_forged(tmp_path):
    import measure_evidence as mod
    cases = [
        [("2026-01-02T00:00:00Z,100,101,99,100"),
         "2026-01-01T00:00:00Z,100,101,99,100"],          # shuffled
        ["2026-01-01T00:00:00Z,500,101,99,100"],          # open>high
        ["2999-01-01T00:00:00Z,100,101,99,100"],          # future
        ["2026-01-01T00:00:00Z,100,101,99,1e999"],        # inf close
        ["2026-01-01T01:00:00+01:00,100,101,99,100",
         "2026-01-01T00:00:00Z,100,101,99,100"],          # dup instant
    ]
    for i, rows in enumerate(cases):
        p = tmp_path / f"e{i}.csv"
        _evidence_csv(p, rows)
        with pytest.raises(ValueError):
            mod._load(p)
    dup = tmp_path / "dup.csv"
    dup.write_text("ts,open,open,high,low,close\n"
                   "2026-01-01T00:00:00Z,100,999,101,99,100\n")
    with pytest.raises(ValueError):
        mod._load(dup)
    real = tmp_path / "real.csv"
    _evidence_csv(real, ["2026-01-01T00:00:00Z,100,101,99,100"])
    link = tmp_path / "link.csv"
    link.symlink_to(real)
    with pytest.raises(ValueError):
        mod._load(link)


def test_measure_evidence_measure_lying_params():
    import measure_evidence as mod
    empty = pd.DataFrame()
    for kw in ({"window": True, "step": 1, "horizon_bars": 1, "spread": 0.3},
               {"window": 10.5, "step": 1, "horizon_bars": 1, "spread": 0.3},
               {"window": 10, "step": 1, "horizon_bars": 1,
                "spread": LyingFloat()},
               {"window": HUGE, "step": 1, "horizon_bars": 1, "spread": 0.3}):
        with pytest.raises(ValueError):
            mod.measure(empty, empty, **kw)


def test_macd_load_forged(tmp_path, monkeypatch):
    import macd_momentum_replay as mod
    export = tmp_path / "export"
    export.mkdir()
    monkeypatch.setattr(mod, "EXPORT", export)
    f = export / "mt5-M1-20251201-20261211.csv"
    f.write_text("time,open,high,low,close\n"
                 "2026-01-02,100,101,99,100\n"
                 "2026-01-01,100,101,99,100\n")  # shuffled: was sorted
    with pytest.raises(ValueError):
        mod.load("M1")
    f.write_text("time,open,high,low,close\n"
                 "2026-01-01,100,101,99,100\n"
                 "2026-01-01,100,102,98,101\n")  # divergent dup
    with pytest.raises(ValueError):
        mod.load("M1")
    with pytest.raises(ValueError):
        mod.load("../../etc/passwd")
    with pytest.raises(ValueError):
        mod.load(LyingStr("M1"))


def test_owner_load_tf_traversal():
    import owner_method_replay as mod
    with pytest.raises(ValueError):
        mod.load("../../etc/passwd")
    with pytest.raises(ValueError):
        mod.load(LyingStr("M15"))


# ------------------------------------------- out refusal / aliasing
def _hardlink_pair(tmp_path):
    victim = tmp_path / "victim.json"
    victim.write_text("ORIGINAL")
    out = tmp_path / "out.json"
    os.link(victim, out)
    return victim, out


def test_measure_context_hardlink_ancestor_out_refused(tmp_path,
                                                        monkeypatch):
    import measure_context_maps as mod
    monkeypatch.setattr(mod, "load_gold_h1",
                        lambda: (_ for _ in ()).throw(
                            AssertionError("computed")))
    victim, out = _hardlink_pair(tmp_path)
    assert mod.main(["--out", str(out)]) == 2
    assert victim.read_text() == "ORIGINAL"
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    assert mod.main(["--out", str(link_dir / "o.json")]) == 2
    assert mod.main(["--out", "  "]) == 2


def test_measure_evidence_out_alias_and_zero_no_overwrite(tmp_path,
                                                          monkeypatch):
    import measure_evidence as mod
    m5 = tmp_path / "m5.csv"
    m5.write_text("keep")
    monkeypatch.setattr(mod, "_load", lambda p: object())
    monkeypatch.setattr(mod, "measure", lambda *a, **k: {
        "samples": 0, "per_direction": {"1": {"wins": 0, "losses": 0}},
        "rows": []})
    base = ["--m5", str(m5), "--m15", str(m5)]
    # --out == input destroys the evidence after load.
    assert mod.main([*base, "--out", str(m5)]) == 2
    assert m5.read_text() == "keep"
    victim, out = _hardlink_pair(tmp_path)
    assert mod.main([*base, "--out", str(out)]) == 2
    assert victim.read_text() == "ORIGINAL"
    # Zero resolved: rc3 and the prior report is NOT overwritten.
    prior = tmp_path / "prior.json"
    prior.write_text("PRIOR")
    assert mod.main([*base, "--out", str(prior)]) == 3
    assert prior.read_text() == "PRIOR"


def test_macd_out_hardlink_and_zero_trades(tmp_path, monkeypatch):
    import macd_momentum_replay as mod
    export = tmp_path / "export"
    export.mkdir()
    frame = pd.DataFrame(
        {"open": [100.0], "high": [101.0], "low": [99.0],
         "close": [100.0]},
        index=pd.DatetimeIndex(["2026-01-01"]))
    monkeypatch.setattr(mod, "load", lambda tf: frame.copy())
    monkeypatch.setattr(mod, "run_config", lambda *a, **k: {
        "trades": [], "signals": [], "open_trade": None})
    victim, out = _hardlink_pair(tmp_path)
    assert mod.main([str(export), str(out)]) == 2
    assert victim.read_text() == "ORIGINAL"
    prior = tmp_path / "prior.json"
    prior.write_text("PRIOR")
    assert mod.main([str(export), str(prior)]) == 3
    assert prior.read_text() == "PRIOR"


def test_pq_variants_out_hardlink_refused_before_load(tmp_path,
                                                      monkeypatch):
    import playbook_quality_variants as mod
    victim, out = _hardlink_pair(tmp_path)
    monkeypatch.setattr(mod, "OUT", out)
    monkeypatch.setattr(mod.obd, "load",
                        lambda tf: (_ for _ in ()).throw(
                            AssertionError("computed")))
    assert mod.main([]) == 2
    assert victim.read_text() == "ORIGINAL"


def test_management_dest_hardlink_refused_before_load(tmp_path,
                                                      monkeypatch):
    import management_variants as mod
    dest = tmp_path / "dest"
    dest.mkdir()
    victim = tmp_path / "victim.json"
    victim.write_text("ORIGINAL")
    os.link(victim, dest / "variants.json")
    monkeypatch.setattr(mod, "DEST", dest)
    monkeypatch.setattr(mod, "load_rows",
                        lambda *a: (_ for _ in ()).throw(
                            AssertionError("computed")))
    assert mod.main([]) == 2
    assert victim.read_text() == "ORIGINAL"


@pytest.mark.parametrize("modname", [
    "hierarchy_variants", "hierarchy2_variants", "indicator_variants",
    "indicator2_variants", "invfloor_variants",
    "owner_method_replay", "owner_shape_replay",
])
def test_out_refusal_helper_covers_hardlink_ancestor(modname, tmp_path):
    mod = __import__(modname)
    _victim, out = _hardlink_pair(tmp_path)
    assert mod._out_refusal(out) is not None
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    assert mod._out_refusal(link_dir / "o.json") is not None
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    assert mod._out_refusal(fifo) is not None
    assert mod._out_refusal(tmp_path / "fresh.json") is None


# ------------------------------------------------ zero / thin verdicts
def _fake_frames():
    idx = pd.date_range("2026-01-01", periods=100, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"time": idx, "open": [100.0] * 100, "high": [101.0] * 100,
         "low": [99.0] * 100, "close": [100.0] * 100}, index=idx)


def test_invfloor_zero_population_rc3_no_write(tmp_path, monkeypatch):
    import invfloor_variants as mod
    frame = _fake_frames()
    monkeypatch.setattr(mod.obd, "load", lambda tf: frame.copy())
    monkeypatch.setattr(mod, "PLAYBOOK_REGISTRY", [])
    monkeypatch.setattr(mod.MarketReader, "read", lambda self, df: [])
    out = tmp_path / "out.json"
    out.write_text("PRIOR")
    assert mod.main(["--out", str(out)]) == 3
    assert out.read_text() == "PRIOR"


def test_invfloor_thin_wire_verdict_refused():
    import invfloor_variants as mod
    # 2 admitted trades used to loosen the invalidation floor.
    rows = ([{"inv_x": 0.6, "tgt_x": 2.0, "fric": 0.01, "r": 0.1}]
            * 2
            + [{"inv_x": 0.35, "tgt_x": 2.0, "fric": 0.01, "r": 2.0}]
            * 2)
    assert mod._wire_floor(rows) == 0.50


def test_owner_replay_zero_rows_rc3_no_write(tmp_path, monkeypatch):
    import owner_method_replay as mod
    frame = _fake_frames()
    monkeypatch.setattr(mod, "load", lambda tf: frame.copy())
    monkeypatch.setattr(mod, "gen_triggers", lambda a, b: ([], {}))
    monkeypatch.setattr(mod, "asof_dir",
                        lambda *a: [0] * len(frame))
    monkeypatch.setattr(mod, "direction_series",
                        lambda df: [0] * len(df))
    monkeypatch.setattr(mod, "key_level",
                        lambda *a: [False] * len(frame))
    out = tmp_path / "out.json"
    out.write_text("PRIOR")
    assert mod.main(["--out", str(out)]) == 3
    assert out.read_text() == "PRIOR"


def test_ob_breaker_zero_tested_rc3_hardlink(tmp_path, monkeypatch):
    import ob_breaker_hold as mod
    monkeypatch.setenv("HOME", str(tmp_path))
    dest_dir = tmp_path / "workspace" / "gs-ob-breaker-verify"
    dest_dir.mkdir(parents=True)
    victim = tmp_path / "victim.json"
    victim.write_text("ORIGINAL")
    os.link(victim, dest_dir / "results.json")
    monkeypatch.setattr(mod, "run_tf", lambda tf: {
        "tf": tf, "smc_ob": {"formed": 0, "tested": 0}})
    assert mod.main([]) == 2
    assert victim.read_text() == "ORIGINAL"
    (dest_dir / "results.json").unlink()
    prior = dest_dir / "results.json"
    prior.write_text("PRIOR")
    assert mod.main([]) == 3
    assert prior.read_text() == "PRIOR"


def test_patterns_zero_sample_exit_code():
    import patterns_replay as mod
    assert mod._exit_code({}) == 3
    assert mod._exit_code({"x": {"n": 0}}) == 3
    assert mod._exit_code({"x": {"n": 5}}) == 0
    import ob_definitions_replay as obd_mod
    assert obd_mod._exit_code(
        {"M15": {"ob_setups": 0, "breaker_setups": 0}}) == 3


def test_measure_context_zero_trade_no_fabricated_hg(monkeypatch,
                                                     tmp_path):
    import measure_context_maps as mod
    idx = pd.date_range("2026-01-01", periods=10, freq="h", tz="UTC")
    df = pd.DataFrame({"close": [100.0] * 10}, index=idx)
    monkeypatch.setattr(mod, "load_gold_h1", lambda: df)
    monkeypatch.setattr(mod, "load_peers", dict)
    monkeypatch.setattr(mod, "read_and_featurize",
                        lambda df, peers: [])
    fake_pb = lambda: NS(name="pb", live_threshold=0.0,
                         candidates=lambda ctx: [])
    for name in ("SweepReversalPlaybook", "FVGMidlinePlaybook",
                 "TrendlineRetestPlaybook"):
        monkeypatch.setattr(mod, name, fake_pb)
    monkeypatch.setattr(mod, "measure_map",
                        lambda outs, states: {d: {} for d in
                                              mod.DIMENSIONS})
    derived = []
    monkeypatch.setattr(mod, "derive_hunting_ground",
                        lambda m, overall: derived.append(overall) or
                        NS(excluded=set(), bonuses={},
                           to_dict=dict))
    out = tmp_path / "maps.json"
    out.write_text("PRIOR")
    assert mod.main(["--out", str(out)]) == 3
    assert derived == []          # no 0.0-fabricated hunting ground
    assert out.read_text() == "PRIOR"


# ------------------------------------------------------- secret leakage
def test_invfloor_error_secret_not_leaked(tmp_path, monkeypatch,
                                          capsys):
    import invfloor_variants as mod
    frame = _fake_frames()
    monkeypatch.setattr(mod.obd, "load", lambda tf: frame.copy())
    monkeypatch.setattr(mod.MarketReader, "read", lambda self, df: [])
    spec = NS(name="boom", native_tf="M15", trigger_tf=None,
              playbook_class=lambda: NS(
                  candidates=lambda ctx: (_ for _ in ()).throw(
                      RuntimeError("token=SECRET123"))))
    monkeypatch.setattr(mod, "PLAYBOOK_REGISTRY", [spec])
    out = tmp_path / "out.json"
    mod.main(["--out", str(out)])
    assert "SECRET123" not in capsys.readouterr().out
    if out.exists():
        assert "SECRET123" not in out.read_text()


def test_pq_audit_error_secret_not_leaked(tmp_path, monkeypatch):
    import playbook_quality_audit as mod
    frame = _fake_frames()
    monkeypatch.setattr(mod.obd, "load", lambda tf: frame.copy())
    monkeypatch.setattr(mod.MarketReader, "read", lambda self, df: [])
    spec = NS(name="boom", native_tf="M15", trigger_tf=None,
              playbook_class=lambda: (_ for _ in ()).throw(
                  RuntimeError("token=SECRET123")))
    monkeypatch.setattr(mod, "PLAYBOOK_REGISTRY", [spec])
    out = tmp_path / "out.json"
    assert mod.main(["--out", str(out)]) == 1
    assert "SECRET123" not in out.read_text()


def test_install_lying_results_and_secret_stderr(monkeypatch, capsys):
    import install_gs_autostart as mod
    monkeypatch.setattr(mod.sys, "platform", "win32")
    monkeypatch.setattr(mod.lib, "opted_out", lambda: False)

    class LyingDict(dict):
        def values(self):
            return ["ok"]

        def items(self):
            return [("GoldenSwing", "ok")]

    monkeypatch.setattr(mod.lib, "self_install",
                        lambda *a, **k: LyingDict(
                            {"GoldenSwing": "failed"}))
    assert mod.install() == 1
    # status(): PS stderr must not echo secrets to the console/log.
    monkeypatch.setattr(mod, "_specs",
                        lambda *a, **k: [NS(name="GoldenSwing")])
    monkeypatch.setattr(mod.lib, "run_ps", lambda script: NS(
        returncode=1, stdout="", stderr="token=SECRET123 failed"))
    monkeypatch.setattr(mod.lib, "_result_rc", lambda res: 1)
    monkeypatch.setattr(mod.lib, "_result_text",
                        lambda res, key: getattr(res, key))
    monkeypatch.setattr(mod.lib, "query_ps", lambda spec: "q")
    assert mod.status() == 1
    assert "SECRET123" not in capsys.readouterr().out


# ------------------------------------------------------------- mtf12
def test_mtf12_run_shadow_forged(monkeypatch, tmp_path):
    import paper_mtf12_shadow as mod
    monkeypatch.setattr(mod, "load_ohlc_csv", lambda p: object())
    monkeypatch.setattr(mod, "infer_tf", lambda df: "H1",
                        raising=False)
    from goldenswing.backtest import mtf12
    monkeypatch.setattr(mtf12, "infer_tf", lambda df: "H1")
    monkeypatch.setattr(mod, "build_tf_frames", lambda *a: {})
    monkeypatch.setattr(mod, "run_mtf12_backtest", lambda *a, **k: {
        "trades": [], "summary": {"total_trades": 0, "total_R": 0.0,
                                  "dollar_pnl": 0.0},
        "feasible_1unit": {"total_trades": 0}})
    appended = []
    monkeypatch.setattr(mod, "append_journal_record",
                        lambda p, r: appended.append(p) or 1)
    csv = tmp_path / "in.csv"
    csv.write_text("x")
    journal = tmp_path / "j.jsonl"
    for kw in ({"balance": HUGE}, {"balance": LyingFloat()},
               {"balance": 1e308}, {"preset": LyingStr("swing")}):
        with pytest.raises(ValueError):
            mod.run_shadow(csv_path=csv, journal_path=journal, **kw)
    # Journal aliasing the input CSV corrupts the evidence.
    with pytest.raises(ValueError):
        mod.run_shadow(csv_path=csv, journal_path=csv)
    victim, hard = _hardlink_pair(tmp_path)
    with pytest.raises(ValueError):
        mod.run_shadow(csv_path=csv, journal_path=hard)
    assert victim.read_text() == "ORIGINAL"
    # Zero trades is INCONCLUSIVE at the CLI, not rc0 success.
    assert mod.main(["--csv", str(csv), "--journal",
                     str(journal)]) == 3


# ------------------------------------------------------------- monday
def test_monday_duplicate_registry_names_fail(monkeypatch):
    import monday_open_sim as mod
    monkeypatch.setattr(mod, "PLAYBOOK_NAMES", ["a", "a"])
    assert mod.main([]) == 1


def test_live_runner_propagates_exit_code(monkeypatch):
    import runpy
    import types
    fake = types.ModuleType("goldenswing.execution.runner")
    fake.main = lambda argv=None: 7  # feed11c delegate takes tokens
    monkeypatch.setitem(sys.modules,
                        "goldenswing.execution.runner", fake)
    script = os.path.join(os.path.dirname(__file__), "..", "scripts",
                          "live_runner.py")
    # feed11c boundary guard refuses unknown argv (pytest's own
    # flags included); honest invocation carries no arguments.
    monkeypatch.setattr(sys, "argv", [script])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(os.path.abspath(script), run_name="__main__")
    assert exc.value.code == 7
