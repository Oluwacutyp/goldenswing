"""Scripts6 slice-C audit: replay/experiment/variant measurement.

Round-6 degenerate angles: forming-HTF lookahead, thin/missing
baseline fabricating EARN, argv ignored (--help overwriting a
report), import-time argv capture, FIFO/symlink outputs, respelled
vocabulary, duplicate counting, hardcoded verdicts, huge-R
overflow, checkpoint traversal/symlink/manifest mismatch.
Destructive probes use scratch dirs only.
"""
from __future__ import annotations

import ast
import fnmatch
import json
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

NAN = float("nan")
INF = float("inf")
PATS = ("*replay*", "experiment_*", "*_variants.py", "measure_*",
        "owner_*", "*session*", "*monday*", "*funnel*",
        "*geometry*", "*hierarchy*", "*indicator*", "*candle*",
        "*families*", "*deadcensus*")


def _scope():
    return sorted(f for f in (REPO / "scripts").glob("*.py")
                  if any(fnmatch.fnmatch(f.name, p) for p in PATS))


def _frame(times, closes):
    idx = pd.DatetimeIndex(times)
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes,
         "close": closes}, index=idx)


# ------------------------------------------------- forming HTF bias
@pytest.mark.parametrize("modname", ["families_hier_variants",
                                     "roster_hier_variants"])
def test_hier_bias_uses_only_closed_htf_bars(modname):
    mod = __import__(modname)
    # D1/H4 bar opening 2026-01-02 closes after any signal that
    # day; its (future) close must not set the bias asof that day.
    times = pd.date_range("2025-01-01", periods=210, freq="D")
    closes = [100.0] * 209 + [1000.0]  # forming bar rockets up
    frames = {"D1": _frame(times, closes),
              "H4": _frame(times, closes)}
    d1, _h4 = mod.bias_series(frames)
    # asof the forming bar's open: last CLOSED bar is flat -> 0,
    # never +1 from the forming close.
    assert d1.asof(times[-1]) == 0
    assert pd.isna(d1.iloc[0]) or d1.iloc[0] == 0


def test_qmlevels_bias_uses_only_closed_bars():
    import qmlevels_hier_variants as mod
    times = pd.date_range("2025-01-01", periods=210, freq="D")
    closes = [100.0] * 209 + [1000.0]
    b = mod.bias(_frame(times, closes))
    assert b.asof(times[-1]) == 0


def test_weakest_htf_aligned_uses_closed_h4_only():
    import weakest_variants as mod
    times = pd.date_range("2026-01-01", periods=3, freq="4h")
    h4 = _frame(times, [100.0, 100.0, 1000.0])
    h4["ema200"] = [100.0, 100.0, 100.0]
    # H1 signal opening 09:00 closes 10:00; H4 bar opening 08:00
    # (close 1000, forming until 12:00) must not align a long.
    t = pd.Timestamp("2026-01-01 09:00")
    assert mod._htf_aligned(h4, t, 1) is None
    # After that H4 closes, a later signal may use it.
    t2 = pd.Timestamp("2026-01-01 13:00")
    assert mod._htf_aligned(h4, t2, 1) is True
    assert mod._htf_aligned(h4, t2, 0) is None
    assert mod._htf_aligned(h4, t2, True) is None


def test_validity_frames_at_excludes_forming_htf():
    import validity_replay as mod
    h1 = pd.DataFrame(
        {"time": pd.date_range("2026-01-01", periods=30, freq="h"),
         "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0})
    h4 = pd.DataFrame(
        {"time": pd.date_range("2026-01-01", periods=8, freq="4h"),
         "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0})
    d1 = pd.DataFrame(
        {"time": pd.date_range("2025-12-30", periods=4, freq="D"),
         "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0})
    # H1 bar j=5 opens 05:00, decision at its close 06:00.  The
    # H4 bar opening 04:00 is forming (closes 08:00): excluded.
    # Only the 00:00 H4 (closed 04:00) is known.
    out = mod.frames_at(h1, h4, d1, 5)
    assert len(out["H4"]["close"]) == 1
    # D1 opening 2026-01-01 is forming all day: excluded.
    assert len(out["D1"]["close"]) == 2
    assert len(out["H1"]["close"]) == 6


def test_validity_unknown_or_respelled_rule_refused():
    import validity_replay as mod

    class LyingStr(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    h1 = pd.DataFrame(
        {"time": pd.date_range("2026-01-01", periods=10, freq="h"),
         "open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.0})
    for rule in ("Validity", "old_4", "junk", "", LyingStr("old4"),
                 None, 4):
        with pytest.raises(ValueError):
            mod.simulate(h1, h1, h1, [1.0] * 10, [], rule)


def test_candles_measure_qm_respelled_tf_refused():
    import candles_replay as mod
    for tf in ("H1", "m15", "M15 ", "", None):
        with pytest.raises(ValueError):
            mod.measure_qm(tf)


# ------------------------------------------- thin/missing baseline
def test_candles_verdict_thin_baseline_or_against_never_earns():
    import candles_replay as mod
    a = {"n": 40, "exp": 0.50, "h1": 0.4, "h2": 0.6}
    base = {"n": 40, "exp": 0.0}
    ag = {"n": 40, "exp": -0.2}
    assert mod._verdict(a, ag, base) == "EARNS"
    # Missing/thin against used to count as "separated".
    assert mod._verdict(a, {"n": 0}, base) == "noise/thin"
    assert mod._verdict(a, {"n": 9, "exp": -9.0}, base) \
        == "noise/thin"
    # One-trade baseline at -5R used to mint a huge delta.
    assert mod._verdict(a, ag, {"n": 1, "exp": -5.0}) \
        == "noise/thin"
    assert mod._verdict(a, ag, {"n": 0}) == "noise/thin"
    # Non-finite / lying counts never earn or invert.
    assert mod._verdict(dict(a, exp=INF), ag, base) == "noise/thin"
    assert mod._verdict(dict(a, n="40"), ag, base) == "noise/thin"
    assert mod._verdict(dict(a, n=True), ag, base) == "noise/thin"
    neg = {"n": 40, "exp": -0.50, "h1": -0.4, "h2": -0.6}
    assert mod._verdict(neg, ag, base) == "INVERTS"
    assert mod._verdict(neg, ag, {"n": 2, "exp": 5.0}) \
        == "noise/thin"


def test_candle_hier_earns_requires_measured_solo():
    import candle_hier_variants as mod
    good = {"n": 40, "exp": 0.2, "h1": 0.1, "h2": 0.3}
    assert mod._earns({"n": 40, "exp": 0.1}, good) is True
    assert mod._earns({"n": 1, "exp": -5.0}, good) is False
    assert mod._earns({"n": 29, "exp": 0.0}, good) is False
    assert mod._earns({"exp": 0.0}, good) is False
    assert mod._earns({"n": "40", "exp": 0.0}, good) is False
    assert mod._earns({"n": 40, "exp": 0.0},
                      dict(good, n="40")) is False


def test_hierarchy2_earners_require_measured_solo():
    import hierarchy2_variants as mod
    out = {"solo": {"n": 1, "exp": -5.0},
           "hier": {"n": 40, "exp": 0.2, "h1": 0.1, "h2": 0.3},
           "hier_m1": {"n": 40, "exp": INF, "h1": 0.1, "h2": 0.3}}
    assert mod._earners(out, ("solo", "hier", "hier_m1")) == []
    out["solo"] = {"n": 40, "exp": 0.0}
    assert mod._earners(out, ("solo", "hier", "hier_m1")) == ["hier"]


def test_costgate_verdict_zero_baseline_is_inconclusive():
    import experiment_costgate as mod
    book0 = {"trades": 0, "return_pct": 0.0, "max_dd_pct": 0.0,
             "pf": None, "win_rate": 0.0, "avg_r": 0.0}
    good = {"trades": 50, "return_pct": 9.0, "max_dd_pct": 1.0,
            "pf": 1.5, "win_rate": 55.0, "avg_r": 0.2}
    v, _why = mod.verdict(book0, good)
    assert v == "INCONCLUSIVE"
    v, _why = mod.verdict(good, book0)
    assert v == "INCONCLUSIVE"
    v, _why = mod.verdict(dict(good, trades=True), good)
    assert v in ("INCONCLUSIVE", "INVALID")
    row = mod._row("x", book0)
    assert "INCONCLUSIVE" in row and "+0.000" not in row
    row = mod._row("x", dict(good, avg_r=NAN))
    assert "invalid" in row


def test_experiment_candles_earn_verdict_finite_only():
    import experiment_candles as mod
    assert mod._earn_verdict(40, 0.20, 40, 0.20) is True
    assert mod._earn_verdict(40, INF, 40, INF) is False
    assert mod._earn_verdict(40, NAN, 60, NAN) is False
    assert mod._earn_verdict("40", 0.20, 40, 0.20) is False
    assert mod._earn_verdict(29, 0.20, 49, 0.20) is False
    assert mod._earn_verdict(0, -9, 0, -9) is False


# ------------------------------------------------ argv / --help
def test_no_arg_scripts_reject_argv_in_guard():
    offenders = []
    for path in _scope():
        src = path.read_text()
        if "ArgumentParser" in src:
            continue
        # Library-only module must also refuse direct execution.
        guard = src[src.rfind('__name__'):] \
            if '__name__' in src else ""
        if "argv" not in guard and "argv" not in src.split(
                "def main")[-1][:200]:
            offenders.append(path.name)
    assert offenders == [], offenders


def test_session_cli_help_and_junk_do_not_measure(tmp_path):
    script = REPO / "scripts" / "session_variants.py"
    for argv, want in ((["--help"], 0), (["--bogus"], 2)):
        proc = subprocess.run(
            [sys.executable, str(script), *argv],
            capture_output=True, text=True, cwd=tmp_path,
            timeout=60, check=False)
        assert proc.returncode == want, proc.stdout + proc.stderr
        assert "V1_killzone" not in proc.stdout


@pytest.mark.parametrize("modname", ["macd_momentum_replay",
                                     "sweep_reclaim_replay"])
def test_no_import_time_argv_capture(modname):
    src = (REPO / "scripts" / f"{modname}.py").read_text()
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.If)):
            continue
        assert "sys.argv" not in ast.get_source_segment(src, node), \
            modname
    mod = __import__(modname)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    for bad in (["a", "b", "c", "d"], ["--bogus-flag"]):
        with pytest.raises(SystemExit) as exc:
            mod.main(bad)
        assert exc.value.code == 2


@pytest.mark.parametrize("modname", ["experiment_costgate",
                                     "experiment_salvage"])
def test_argv_param_is_not_ignored(modname):
    mod = __import__(modname)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    assert mod.main(["--bogus-flag"]) == 2


def test_weakest_junk_argv_does_not_run_main(monkeypatch):
    import weakest_variants as mod
    monkeypatch.setattr(sys, "argv", ["weakest", "--help"])
    with pytest.raises(SystemExit) as exc:
        mod._cli()
    assert exc.value.code == 0
    monkeypatch.setattr(sys, "argv", ["weakest", "junk", "extra"])
    with pytest.raises(SystemExit) as exc:
        mod._cli()
    assert exc.value.code == 2


# ------------------------------------------------ FIFO / symlink out
@pytest.mark.parametrize("modname,extra", [
    ("geometry_variants", []), ("invfloor_variants", []),
    ("fib_ext_replay", []), ("floor_repair_replay", []),
    ("funnel_seam_expectancy", []), ("owner_method_replay", []),
    ("owner_shape_replay", []), ("strictness_replay", []),
    ("breadth_replay", []),
])
def test_fifo_out_refused_before_compute(monkeypatch, tmp_path,
                                         modname, extra):
    mod = __import__(modname)
    fifo = tmp_path / "out.json"
    os.mkfifo(fifo)
    monkeypatch.setattr(sys, "argv",
                        [modname, "--out", str(fifo), *extra])
    assert mod.main() == 2
    assert fifo.exists()


def test_fifo_out_refused_measure_and_fx(tmp_path, monkeypatch):
    import fx_pairs_replay as fx
    import measure_context_maps as maps
    import measure_evidence as ev
    fifo = tmp_path / "out.json"
    os.mkfifo(fifo)
    assert maps.main(["--out", str(fifo)]) == 2
    m5 = tmp_path / "m5.csv"
    m5.write_text("ts,open,high,low,close\n")
    assert ev.main(["--m5", str(m5), "--m15", str(m5),
                    "--out", str(fifo)]) == 2
    monkeypatch.setattr(sys, "argv",
                        ["fx", str(tmp_path), "--out", str(fifo)])
    assert fx.main() == 2


def test_hardcoded_dest_checks_cover_file_not_only_dir():
    # Dest-dir-only symlink checks let a symlinked/FIFO report
    # file inside the dir be written through / block forever.
    offenders = []
    for path in _scope():
        src = path.read_text()
        if (("dest.is_symlink()" in src
             or "out.is_symlink()" in src)
                and "is_file" not in src
                and "S_ISREG" not in src):
            offenders.append(path.name)
    assert offenders == [], offenders


# ------------------------------------------------ duplicate counting
def test_score_duplicate_candidates_counted_once():
    import score_hot_scalp_replay as mod
    cand = {"strategy": "s", "direction": 1,
            "entry_reference": 100, "structural_stop": 99,
            "target_reference": 102,
            "trigger_ts": "2026-01-01T00:00:00"}
    frame = pd.DataFrame(
        {"bid": [103.0], "ask": [103.2]},
        index=pd.DatetimeIndex(["2026-01-01 00:01"]))
    out = mod.score_candidates([cand, dict(cand), dict(cand)],
                               frame)
    assert out["totals"]["candidates"] == 1
    assert out["totals"]["wins"] == 1
    assert out["duplicates"] == 2
    # Float/lying direction is not a direction.
    out = mod.score_candidates([dict(cand, direction=1.0)], frame)
    assert out["totals"]["invalid_entry"] == 1


# ------------------------------------------------ huge R overflow
@pytest.mark.parametrize("modname,fn", [
    ("families_hier_variants", "summ"),
    ("hierarchy_variants", "summ"),
    ("weakest_variants", "summ"),
    ("geometry_variants", "_summ"),
    ("funnel_seam_expectancy", "_summ"),
    ("roster_hier_variants", "summ"),
    ("qmlevels_hier_variants", "summ"),
])
def test_summ_huge_r_stays_json_finite(modname, fn):
    mod = __import__(modname)
    s = getattr(mod, fn)([1e308, 1e308])
    json.dumps(s, allow_nan=False)
    # |R|>1e6 is corrupt: counted invalid, never expectancy.
    assert s["n"] == 0 and s["nonfinite"] == 2
    total = s.get("total", s.get("total_r"))
    assert total is None or abs(total) != INF


# ------------------------------------------------ hardcoded verdicts
def test_marco_ote_reports_carry_no_hardcoded_verdict_numbers():
    for name in ("experiment_marco_sweep", "experiment_ote_entry"):
        src = (REPO / "scripts" / f"{name}.py").read_text()
        for stale in ("-28.89", "-30.25", "+0.84R", "KILLED as an",
                      "Status: killed"):
            assert stale not in src, (name, stale)


# ------------------------------------------------ checkpoint safety
def _ckpt_bundle(**over):
    bundle = {"format": None, "params": {"days": 1},
              "next_index": 5, "next_day": "2026-01-02",
              "journal_lines": 1, "wall_time": 0.0,
              "runner_state": {}, "sub": {}, "script_state": {}}
    bundle.update(over)
    return bundle


def test_checkpoint_day_traversal_and_fifo_tmp_refused(tmp_path):
    import replay_checkpoint as ck
    bundle = _ckpt_bundle(format=ck.FORMAT,
                          next_day="../../escape")
    with pytest.raises((ValueError, ck.CheckpointError)):
        ck.write_checkpoint(tmp_path, bundle)
    assert not (tmp_path.parent / "escape.pkl").exists()
    # Pre-planted FIFO at the atomic-write tmp path must not block
    # or be written through.
    victim = tmp_path / "manifest.json"
    os.mkfifo(tmp_path / "manifest.json.tmp")
    with pytest.raises((ValueError, ck.CheckpointError, OSError)):
        ck._atomic_write_bytes(victim, b"{}")
    link = tmp_path / "link.json"
    target = tmp_path / "target.json"
    target.write_text("keep")
    (tmp_path / "link.json.tmp").symlink_to(target)
    with pytest.raises((ValueError, ck.CheckpointError, OSError)):
        ck._atomic_write_bytes(link, b"{}")
    assert target.read_text() == "keep"


def test_checkpoint_manifest_bundle_mismatch_refused(tmp_path):
    import replay_checkpoint as ck
    (tmp_path / "mt5_journal.jsonl").write_text('{"a": 1}\n')
    bundle = _ckpt_bundle(format=ck.FORMAT)
    manifest = ck.write_checkpoint(tmp_path, bundle)
    assert ck.read_checkpoint(tmp_path, {"days": 1}) is not None
    # Bool/int respelling of params is a different run.
    assert ck.read_checkpoint(tmp_path, {"days": True}) is None
    # Manifest next_index disagreeing with the bundle: no resume.
    mpath = tmp_path / ck.MANIFEST_NAME
    bad = dict(manifest, next_index=999)
    mpath.write_text(json.dumps(bad))
    assert ck.read_checkpoint(tmp_path, {"days": 1}) is None
    bad = dict(manifest, journal_lines=999)
    mpath.write_text(json.dumps(bad))
    assert ck.read_checkpoint(tmp_path, {"days": 1}) is None
    # Symlinked pickle / ckpt dir escaping the tmpdir: no resume.
    mpath.write_text(json.dumps(manifest))
    pkl = tmp_path / manifest["pickle_file"]
    outside = tmp_path.parent / f"{tmp_path.name}-outside.pkl"
    outside.write_bytes(pkl.read_bytes())
    pkl.unlink()
    pkl.symlink_to(outside)
    assert ck.read_checkpoint(tmp_path, {"days": 1}) is None


def test_checkpoint_journal_kept_line_is_the_nth_line(tmp_path):
    import replay_checkpoint as ck
    journal = tmp_path / "mt5_journal.jsonl"
    # Kept line (1st) torn, later partial-day line parses: the
    # old check read the LAST line and trusted the checkpoint.
    journal.write_text("{torn\n{\"ok\": 1}\n")
    assert ck._journal_last_line_parses(journal, 1) is False
    journal.write_text("{\"ok\": 1}\n{torn partial day\n")
    assert ck._journal_last_line_parses(journal, 1) is True


def test_checkpoint_restore_refuses_symlink_targets(tmp_path):
    import replay_checkpoint as ck
    ckpt = tmp_path / "ckpt_files_x"
    ckpt.mkdir()
    (ckpt / "state.json").write_text("new")
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    (tmp_path / "state.json").symlink_to(victim)
    with pytest.raises((ValueError, ck.CheckpointError, OSError)):
        ck._restore_tmpdir_files(tmp_path, ckpt)
    assert victim.read_text() == "keep"


# ------------------------------------------------ composed rehearsal
def test_composed_forming_htf_thin_baseline_duplicates_no_earn():
    """Forming-HTF bias + thin baseline + duplicated candidates
    composed must not manufacture an EARN or inflate n."""
    import candles_replay as candles
    import families_hier_variants as fam
    import score_hot_scalp_replay as score
    times = pd.date_range("2025-01-01", periods=210, freq="D")
    closes = [100.0] * 209 + [1000.0]
    d1, _ = fam.bias_series({"D1": _frame(times, closes),
                             "H4": _frame(times, closes)})
    assert d1.asof(times[-1]) == 0  # forming bar gives no bias
    a = {"n": 40, "exp": 0.5, "h1": 0.4, "h2": 0.6}
    assert candles._verdict(a, {"n": 0}, {"n": 1, "exp": -5.0}) \
        == "noise/thin"
    cand = {"strategy": "s", "direction": 1,
            "entry_reference": 100, "structural_stop": 99,
            "target_reference": 102,
            "trigger_ts": "2026-01-01T00:00:00"}
    frame = pd.DataFrame(
        {"bid": [103.0], "ask": [103.2]},
        index=pd.DatetimeIndex(["2026-01-01 00:01"]))
    out = score.score_candidates([cand] * 30, frame)
    assert out["totals"]["resolved"] == 1  # not n=30 by duplication


def test_dest_variants_zero_sample_guard_and_trigger_vocab():
    for name in ("candle_hier_variants", "deadcensus_variants",
                 "hierarchy_variants", "hierarchy2_variants",
                 "indicator_variants", "indicator2_variants",
                 "families_hier_variants", "roster_hier_variants",
                 "qmlevels_hier_variants",
                 "playbook_quality_variants", "qm_validity_replay",
                 "validity_replay", "candles_replay"):
        src = (REPO / "scripts" / f"{name}.py").read_text()
        assert "INCONCLUSIVE" in src and "return 3" in src, name
        assert ("raise SystemExit(main())" in src
                or "raise SystemExit(main(sys.argv[1:]))" in src), name
    for name in ("candle_hier_variants", "hierarchy_variants",
                 "deadcensus_variants", "hierarchy2_variants"):
        src = (REPO / "scripts" / f"{name}.py").read_text()
        # Respelled trigger TF must not fall through to M1 BOS.
        assert "trigger tf" in src, name
