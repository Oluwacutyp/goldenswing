"""Scripts7 slice-C audit: scripts/[q-z]*.py degenerate CLI.

Round-7 angles beyond round6: argparse abbreviation, duplicate
flags (incl. via sys.argv when main() is called with argv=None),
--help/ignored argv on the no-argparse scripts, blank options
silently falling back to defaults, respelled numerics (unicode
digits / underscores), lying float subclasses in the _fin copies,
FIFO/ancestor-symlink/hardlink report destinations, TOCTOU flips
between check and write, duplicate-key/NaN JSONL, censored tick
rows, and lying rc on zero samples.  Scratch dirs only.
"""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))


class LyingFloat(float):
    """Stored -5.0, claims +999 through __float__."""

    def __float__(self):
        return 999.0


def _boom(*a, **k):
    raise AssertionError("heavy path must not run")


# ------------------------------------------- abbreviation (static)
def test_every_qz_parser_disables_abbreviation():
    bad = []
    for path in sorted((REPO / "scripts").glob("[q-z]*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = getattr(func, "attr", getattr(func, "id", ""))
            if name != "ArgumentParser":
                continue
            kw = {k.arg: k.value for k in node.keywords}
            val = kw.get("allow_abbrev")
            if not (isinstance(val, ast.Constant)
                    and val.value is False):
                bad.append(f"{path.name}:{node.lineno}")
    assert bad == []


def test_range_abbreviated_json_flag_refused(tmp_path):
    import range_promotion_report as mod
    with pytest.raises(SystemExit) as exc:
        mod.main([str(tmp_path / "missing.jsonl"),
                  "--jso", str(tmp_path / "out.json")])
    assert exc.value.code == 2


# ------------------------------------------- duplicate flags
def test_range_duplicate_json_refused(tmp_path, capsys):
    import range_promotion_report as mod
    rc = mod.main([str(tmp_path / "missing.jsonl"),
                   "--json", str(tmp_path / "a.json"),
                   "--json=" + str(tmp_path / "b.json")])
    assert rc == 2
    assert "duplicate" in capsys.readouterr().err


def test_validate_forecast_duplicate_via_sys_argv(
        tmp_path, monkeypatch, capsys):
    # Guard calls main() with argv=None: the duplicate check used
    # to see None and wave CLI duplicates through (last-wins).
    import validate_forecast as mod
    monkeypatch.setattr(sys, "argv", [
        "validate_forecast.py", "--journal",
        str(tmp_path / "missing.jsonl"),
        "--out", str(tmp_path / "a.md"),
        "--out", str(tmp_path / "b.md")])
    assert mod.main() == 2
    assert "duplicate" in capsys.readouterr().err


def test_train_forecast_duplicate_via_sys_argv(
        tmp_path, monkeypatch, capsys):
    import train_forecast as mod
    monkeypatch.setattr(mod, "load_gold_h1", _boom)
    monkeypatch.setattr(sys, "argv", [
        "train_forecast.py", "--out", str(tmp_path / "a.joblib"),
        "--out", str(tmp_path / "b.joblib")])
    assert mod.main() == 2
    assert "duplicate" in capsys.readouterr().err


def test_sleeves_duplicate_out_refused_before_load(
        tmp_path, monkeypatch, capsys):
    import sleeves_heldout as mod
    monkeypatch.setattr(mod, "load_csv", _boom)
    rc = mod.main(["--out", str(tmp_path / "a.md"),
                   "--out", str(tmp_path / "b.md")])
    assert rc == 2
    assert "duplicate" in capsys.readouterr().err


def test_risk_reset_duplicate_reason_refused(tmp_path, capsys):
    import risk_reset as mod
    # feed11c: redacted argparse refusal raises SystemExit(2)
    # instead of returning 2; duplicate still named, no reset.
    with pytest.raises(SystemExit) as exc:
        mod.main(["--reason", "first", "--reason", "second",
                  "--state", str(tmp_path / "missing.json")])
    assert exc.value.code == 2
    assert "duplicate" in capsys.readouterr().err


def test_walkforward_duplicate_refused_before_load(monkeypatch):
    import walkforward as mod
    monkeypatch.setattr(mod, "load_gold_h1", _boom)
    assert mod.main(["--train-months", "12",
                     "--train-months", "6"]) == 2


def test_score_duplicate_horizon_refused(tmp_path, capsys):
    import score_hot_scalp_replay as mod
    rc = mod.main([str(tmp_path / "a.jsonl"),
                   str(tmp_path / "t.csv"),
                   "--horizon-minutes", "60",
                   "--horizon-minutes", "30"])
    assert rc == 2
    assert "duplicate" in capsys.readouterr().err


@pytest.mark.parametrize("modname,argv", [
    ("smc_crosscheck", ["x.csv", "--json", "a.json",
                        "--json", "b.json"]),
    ("strictness_replay", ["--out", "a.json", "--out", "b.json"]),
    ("refusal_split_replay", ["--days", "5", "--days", "6"]),
    ("store_trigger_replay", ["--days", "5", "--days", "6"]),
])
def test_no_argv_mains_honour_and_dedupe_argv(modname, argv):
    mod = __import__(modname)
    assert mod.main(argv) == 2


@pytest.mark.parametrize("modname", ["sequence_replay",
                                     "trend_replay"])
def test_sequence_trend_help_and_junk(modname):
    mod = __import__(modname)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        mod.main(["--hel"])
    assert exc.value.code == 2


# ------------------------------------------- no-argparse scripts
@pytest.mark.parametrize("modname,loader", [
    ("sensitivity_marco_touches", "load_gold_h1"),
    ("test_fvg_htf", "load_h1"),
    ("test_tier1_veto", "load_h1"),
])
def test_no_arg_scripts_help_junk(modname, loader, monkeypatch):
    mod = __import__(modname)
    monkeypatch.setattr(mod, loader, _boom)
    assert mod.main(["--help"]) == 0
    assert mod.main(["junk"]) == 2
    assert mod.main(["--help", "--help"]) == 2


def test_sensitivity_all_zero_sample_is_inconclusive(monkeypatch):
    import sensitivity_marco_touches as mod
    df = pd.DataFrame({"close": [1.0, 2.0]})
    monkeypatch.setattr(mod, "load_gold_h1", lambda: df)
    monkeypatch.setattr(mod, "read_and_featurize",
                        lambda d: [None, None])
    monkeypatch.setattr(mod, "_years", lambda d: 1.0)
    monkeypatch.setattr(mod.M, "scan_variant",
                        lambda *a, **k: [])
    monkeypatch.setattr(mod.M, "simulate_hits",
                        lambda *a, **k: [])
    monkeypatch.setattr(mod, "build_book", lambda *a, **k: [])
    monkeypatch.setattr(mod, "book_metrics",
                        lambda *a, **k: {"trades": 0, "pf": 0.0,
                                         "return_pct": 0.0,
                                         "win_rate": 0.0})
    monkeypatch.setattr(mod, "slice_stats",
                        lambda *a, **k: {"n": 0, "avg_r": 0.0})
    assert mod.main([]) == 3


def test_tier1_zero_zones_inconclusive_not_crash(monkeypatch):
    import test_tier1_veto as mod
    monkeypatch.setattr(mod, "load_h1",
                        lambda p: ([], [], [], [], []))
    assert mod.main([]) == 3


def test_fvg_htf_zero_touches_no_div_zero():
    import test_fvg_htf as mod
    flat = [100.0] * 60
    assert mod.run("H4", flat, flat, flat, flat) == 0


@pytest.mark.parametrize("modname", ["weakest_variants",
                                     "sequence_replay",
                                     "trend_replay"])
def test_guard_propagates_rc(modname):
    src = (REPO / "scripts" / f"{modname}.py").read_text()
    guard = src.rsplit('if __name__', 1)[-1]
    assert "SystemExit" in guard


# ------------------------------------------- blank = ignored
@pytest.mark.parametrize("modname", ["refusal_split_replay",
                                     "store_trigger_replay"])
@pytest.mark.parametrize("flag", ["--tmpdir", "--start"])
def test_replay_blank_option_refused(modname, flag, monkeypatch):
    mod = __import__(modname)
    monkeypatch.setattr(mod, "_load", _boom)
    assert mod.main([flag, ""]) == 2


def test_smc_blank_json_refused(monkeypatch):
    import smc_crosscheck as mod
    monkeypatch.setattr(mod, "load_bars", _boom)
    assert mod.main(["x.csv", "--json", ""]) == 2


def test_strictness_blank_out_refused(monkeypatch):
    import strictness_replay as mod
    monkeypatch.setattr(mod.obd, "load", _boom)
    assert mod.main(["--out", ""]) == 2


def test_research_blank_export_dir_refused(monkeypatch):
    import research_harness_proof as mod
    monkeypatch.setattr(mod, "load_mt5_export", _boom)
    assert mod.main([""]) == 2


def test_sweep_blank_export_dir_refused(monkeypatch):
    import sweep_reclaim_replay as mod
    monkeypatch.setattr(mod, "load", _boom)
    assert mod.main([""]) == 2


def test_validate_qm_blank_csv_refused(monkeypatch):
    import validate_qm_d1 as mod
    monkeypatch.setattr(mod, "load_native_d1", _boom)
    assert mod.main(["--csv", ""]) == 2


def test_replay_hot_blank_and_ignored_options(tmp_path, capsys):
    import replay_hot_scalp as mod
    base = ["--m1", str(tmp_path / "m1.csv"),
            "--m5", str(tmp_path / "m5.csv"),
            "--m15", str(tmp_path / "m15.csv"),
            "--ticks", str(tmp_path / "t.csv"),
            "--store", str(tmp_path / "s.db"),
            "--out", str(tmp_path / "o.jsonl")]
    assert mod.main(base + ["--tick-start", ""]) == 2
    assert "blank" in capsys.readouterr().err
    assert mod.main(base + ["--symbol", "  "]) == 2
    # --h1/--workdir without --live-path were silently ignored.
    assert mod.main(base + ["--h1", str(tmp_path / "h1.csv")]) == 2
    assert mod.main(base + ["--tick-start", "2026-01-02",
                            "--tick-end", "2026-01-01"]) == 2


# ------------------------------------------- respelled numerics
def test_walkforward_unicode_and_huge_months(monkeypatch):
    import walkforward as mod
    monkeypatch.setattr(mod, "load_gold_h1", _boom)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--train-months", "١٢"])
    assert exc.value.code == 2
    assert mod.main(["--train-months", "999999999999999999"]) == 2
    assert mod.main(["--step-months", "999999999999999999"]) == 2


def test_refusal_underscore_days(monkeypatch):
    import refusal_split_replay as mod
    monkeypatch.setattr(mod, "_load", _boom)
    with pytest.raises(SystemExit) as exc:
        mod.main(["--days", "1_0"])
    assert exc.value.code == 2


def test_score_underscore_horizon(tmp_path, capsys):
    import score_hot_scalp_replay as mod
    with pytest.raises(SystemExit) as exc:
        mod.main([str(tmp_path / "a.jsonl"),
                  str(tmp_path / "t.csv"),
                  "--horizon-minutes", "1_20"])
    assert exc.value.code == 2


def test_validate_judgment_unicode_horizon(tmp_path):
    import validate_judgment as mod
    with pytest.raises(SystemExit) as exc:
        mod.main(["--journal", str(tmp_path / "j.jsonl"),
                  "--horizon", "٤"])
    assert exc.value.code == 2


def test_replay_hot_unicode_max_ticks(tmp_path):
    import replay_hot_scalp as mod
    with pytest.raises(SystemExit) as exc:
        mod.main(["--m1", "a", "--m5", "b", "--m15", "c",
                  "--ticks", "d", "--store", "e", "--out", "f",
                  "--max-ticks", "١٠"])
    assert exc.value.code == 2


# ------------------------------------------- report destinations
@pytest.mark.parametrize("modname", ["sleeves_heldout",
                                     "variant_heldout"])
@pytest.mark.parametrize("kind", ["fifo", "ancestor", "hardlink"])
def test_heldout_out_refusals(modname, kind, tmp_path,
                              monkeypatch):
    mod = __import__(modname)
    monkeypatch.setattr(mod, "load_csv", _boom)
    if kind == "fifo":
        out = tmp_path / "report.md"
        os.mkfifo(out)
    elif kind == "ancestor":
        real = tmp_path / "real"
        (real / "sub").mkdir(parents=True)
        link = tmp_path / "link"
        link.symlink_to(real, target_is_directory=True)
        out = link / "sub" / "report.md"
    else:
        victim = tmp_path / "victim.md"
        victim.write_text("precious")
        out = tmp_path / "report.md"
        os.link(victim, out)
    assert mod.main(["--out", str(out)]) == 2


@pytest.mark.parametrize("kind", ["fifo", "ancestor", "hardlink"])
def test_smc_json_refusals(kind, tmp_path, monkeypatch):
    import smc_crosscheck as mod
    monkeypatch.setattr(mod, "load_bars", _boom)
    if kind == "fifo":
        out = tmp_path / "out.json"
        os.mkfifo(out)
    elif kind == "ancestor":
        real = tmp_path / "real"
        (real / "sub").mkdir(parents=True)
        link = tmp_path / "link"
        link.symlink_to(real, target_is_directory=True)
        out = link / "sub" / "out.json"
    else:
        victim = tmp_path / "victim.json"
        victim.write_text("precious")
        out = tmp_path / "out.json"
        os.link(victim, out)
    assert mod.main(["x.csv", "--json", str(out)]) == 2


@pytest.mark.parametrize("kind", ["ancestor", "hardlink"])
def test_strictness_out_refusals(kind, tmp_path, monkeypatch):
    import strictness_replay as mod
    monkeypatch.setattr(mod.obd, "load", _boom)
    if kind == "ancestor":
        real = tmp_path / "real"
        (real / "sub").mkdir(parents=True)
        link = tmp_path / "link"
        link.symlink_to(real, target_is_directory=True)
        out = link / "sub" / "out.json"
    else:
        victim = tmp_path / "victim.json"
        victim.write_text("precious")
        out = tmp_path / "out.json"
        os.link(victim, out)
    assert mod.main(["--out", str(out)]) == 2


def test_validate_judgment_toctou_symlink_flip(tmp_path,
                                               monkeypatch):
    import validate_judgment as mod
    journal = tmp_path / "j.jsonl"
    journal.write_text("{}\n")
    victim = tmp_path / "victim.md"
    victim.write_text("precious")
    out = tmp_path / "report.md"
    monkeypatch.setattr(mod, "read_journal",
                        lambda p: ([{"x": 1}], 0))

    def flip(records, horizon_h, malformed):
        out.symlink_to(victim)
        return {"ok": True}

    monkeypatch.setattr(mod, "validate", flip)
    monkeypatch.setattr(mod, "render_markdown",
                        lambda r: "report")
    rc = mod.main(["--journal", str(journal),
                   "--out", str(out)])
    assert rc == 2
    assert victim.read_text() == "precious"


def test_range_symlinked_journal_refused(tmp_path):
    import range_promotion_report as mod
    real = tmp_path / "real.jsonl"
    real.write_text("")
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    assert mod.main([str(link)]) == 2


def test_confluence_journal_ancestor_symlink_even_force(tmp_path):
    import run_confluence_book as mod
    real = tmp_path / "real"
    real.mkdir()
    victim = real / "journal.jsonl"
    victim.write_text("precious")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert mod._journal_refusal(link / "journal.jsonl",
                                force=True) is not None
    fifo = tmp_path / "fifo.jsonl"
    os.mkfifo(fifo)
    assert mod._journal_refusal(fifo, force=True) is not None


def test_vertical_ancestor_symlink_and_unicode_asof(tmp_path):
    import vertical_slice as mod
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert mod.main(["--out-dir", str(link / "sub")]) == 2
    assert mod.main(["--m1-dir", str(link)]) == 2
    assert mod.main(["--as-of", "٢٠٢٦-01-01"]) == 2


def test_research_ancestor_symlink_export(tmp_path, monkeypatch):
    import research_harness_proof as mod
    monkeypatch.setattr(mod, "load_mt5_export", _boom)
    real = tmp_path / "real"
    (real / "export").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert mod.main([str(link / "export")]) == 2


# ------------------------------------------- lying subclasses
@pytest.mark.parametrize("modname", [
    "qm_checklist_replay", "qm_validity_replay",
    "qmlevels_hier_variants", "risk_calibration",
    "risk_sizing_sim", "roster_hier_variants",
    "sleeves_heldout", "store_trigger_replay",
    "sweep_reclaim_replay", "validity_replay",
    "variant_heldout", "weakest_variants",
])
def test_fin_rejects_lying_float(modname):
    mod = __import__(modname)
    assert mod._fin(LyingFloat(-5.0)) is None


def test_session_stat_lying_and_huge():
    import session_variants as mod
    df = pd.DataFrame({"r": pd.Series(
        [LyingFloat(-5.0), 1e308, 1.0], dtype=object)})
    out = mod.stat(df)
    assert out["n"] == 1
    assert out["exp"] == 1.0
    assert out["invalid"] == 2


def test_score_lying_float_and_huge_r():
    import score_hot_scalp_replay as mod
    ticks = pd.DataFrame(
        {"bid": [101.0], "ask": [101.0]},
        index=pd.DatetimeIndex(["2026-01-01T01:00:00Z"]))
    cand = {"trigger_ts": "2026-01-01T00:00:00Z", "direction": 1,
            "entry_reference": LyingFloat(100.0),
            "structural_stop": 99.0, "target_reference": 101.0,
            "strategy": "x"}
    out = mod.score_candidates([cand], ticks)
    assert out["totals"]["invalid_entry"] == 1
    # Tiny risk minting a million-R win is corrupt geometry.
    cand2 = dict(cand, entry_reference=100.0,
                 structural_stop=99.999999,
                 target_reference=101.0)
    out2 = mod.score_candidates([cand2], ticks)
    assert out2["totals"]["invalid_entry"] == 1


def test_score_expiry_before_trigger_and_dup_ticks():
    import score_hot_scalp_replay as mod
    ticks = pd.DataFrame(
        {"bid": [101.0, 90.0], "ask": [101.0, 90.0]},
        index=pd.DatetimeIndex(["2026-01-01T01:00:00Z"] * 2))
    cand = {"trigger_ts": "2026-01-01T00:00:00Z", "direction": 1,
            "entry_reference": 100.0, "structural_stop": 99.0,
            "target_reference": 101.0, "strategy": "x",
            "expiry_ts": "2025-12-31T00:00:00Z"}
    single = ticks.iloc[:1]
    out = mod.score_candidates([cand], single)
    assert out["totals"]["invalid_entry"] == 1
    cand.pop("expiry_ts")
    with pytest.raises(ValueError):
        mod.score_candidates([cand], ticks)


def test_score_strategy_label_sanitised():
    import score_hot_scalp_replay as mod
    ticks = pd.DataFrame(
        {"bid": [101.0], "ask": [101.0]},
        index=pd.DatetimeIndex(["2026-01-01T01:00:00Z"]))
    cand = {"trigger_ts": "2026-01-01T00:00:00Z", "direction": 1,
            "entry_reference": 100.0, "structural_stop": 99.0,
            "target_reference": 101.0,
            "strategy": "tok\x1b[31men\nforged"}
    out = mod.score_candidates([cand], ticks)
    (name,) = out["per_strategy"]
    assert "\x1b" not in name and "\n" not in name


def test_score_duplicate_key_and_nan_jsonl(tmp_path):
    import score_hot_scalp_replay as mod
    ticks = tmp_path / "t.csv"
    ticks.write_text("time,bid,ask\n2026-01-01T01:00:00Z,101,101\n")
    for payload in (
            ('{"event":"candidate_shadow","direction":1,'
             '"direction":-1}\n'),
            '{"event":"candidate_shadow","entry_reference":NaN}\n',
            ('{"event":"candidate_shadow",'
             '"entry_reference":1e999}\n')):
        replay = tmp_path / "r.jsonl"
        replay.write_text(payload)
        assert mod.main([str(replay), str(ticks)]) == 2
    # Symlinked replay input is not read through.
    real = tmp_path / "real.jsonl"
    real.write_text("{}\n")
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    assert mod.main([str(link), str(ticks)]) == 2


# ------------------------------------------- replay_hot inputs
def _write_csv(path, text):
    path.write_text(text)
    return path


def test_replay_hot_frame_degenerates(tmp_path):
    import replay_hot_scalp as mod
    head = "time,open,high,low,close\n"
    cases = {
        "nan": head + "2026-01-01T00:00:00Z,100,101,99,NaN\n",
        "inf": head + "2026-01-01T00:00:00Z,100,1e999,99,100\n",
        "dup_ts": head
        + "2026-01-01T00:00:00Z,100,101,99,100\n"
        + "2026-01-01T00:00:00Z,200,201,199,200\n",
        "unsorted": head
        + "2026-01-01T01:00:00Z,100,101,99,100\n"
        + "2026-01-01T00:00:00Z,100,101,99,100\n",
        "dup_col": "time,open,Open,high,low,close\n"
        "2026-01-01T00:00:00Z,100,200,101,99,100\n",
    }
    for name, text in cases.items():
        path = _write_csv(tmp_path / f"{name}.csv", text)
        with pytest.raises(ValueError):
            mod._read_frame(path, "M1")
    real = _write_csv(tmp_path / "real.csv",
                      head + "2026-01-01T00:00:00Z,100,101,99,100\n")
    link = tmp_path / "link.csv"
    link.symlink_to(real)
    with pytest.raises((ValueError, FileNotFoundError)):
        mod._read_frame(link, "M1")


def test_replay_hot_tick_degenerates(tmp_path):
    import replay_hot_scalp as mod
    cases = {
        "inf_ask": "time,bid,ask\n2026-01-01T00:00:00Z,100,1e999\n",
        "censored": "time,bid,ask\n2026-01-01T00:00:00Z,100,101\n"
                    "2026-01-01T00:01:00Z,-5,101\n",
        "dup_ts": "time,bid,ask\n2026-01-01T00:00:00Z,100,101\n"
                  "2026-01-01T00:00:00Z,200,201\n",
        "unsorted": "time,bid,ask\n2026-01-01T01:00:00Z,100,101\n"
                    "2026-01-01T00:00:00Z,100,101\n",
    }
    for name, text in cases.items():
        path = _write_csv(tmp_path / f"{name}.csv", text)
        with pytest.raises(ValueError):
            mod._read_ticks(path)


def test_replay_hot_empty_window_not_rc0(tmp_path, monkeypatch):
    import replay_hot_scalp as mod
    frame = pd.DataFrame(
        {"open": [100.0], "high": [101.0], "low": [99.0],
         "close": [100.0], "volume": [0.0]},
        index=pd.DatetimeIndex(["2026-01-01T00:00:00Z"]))
    ticks = pd.DataFrame(
        {"time": pd.DatetimeIndex(["2026-01-01T00:00:00Z"]),
         "bid": [100.0], "ask": [101.0]})
    monkeypatch.setattr(mod, "_read_frame",
                        lambda p, tf: frame)
    monkeypatch.setattr(mod, "_read_ticks", lambda p: ticks)
    rc = mod.main([
        "--m1", "a", "--m5", "b", "--m15", "c", "--ticks", "d",
        "--store", str(tmp_path / "s.db"),
        "--out", str(tmp_path / "o.jsonl"),
        "--tick-start", "2027-01-01", "--tick-end", "2027-01-02"])
    assert rc == 3


# ------------------------------------------- remeasure help
def test_remeasure_help_rc0(capsys):
    import remeasure_fresh_level as fresh
    import remeasure_m1bos as m1bos
    assert fresh.main(["--help"]) == 0
    assert m1bos.main(["remeasure_m1bos.py", "--help"]) == 0
    assert fresh.main([""]) == 2
    assert m1bos.main(["remeasure_m1bos.py", ""]) == 2


def test_heldout_zero_measured_no_overwrite_helper(tmp_path):
    for modname in ("sleeves_heldout", "variant_heldout"):
        mod = __import__(modname)
        out = tmp_path / f"{modname}.md"
        out.write_text("previous report")
        assert mod._write_report(out, "new", measured=False) == 3
        assert out.read_text() == "previous report"
        assert mod._write_report(out, "new", measured=True) == 0
        assert out.read_text() == "new"


def test_risk_sizing_main_none_honours_sys_argv(monkeypatch):
    import risk_sizing_sim as mod
    monkeypatch.setattr(mod, "r_stream", _boom)
    monkeypatch.setattr(sys, "argv",
                        ["risk_sizing_sim.py", "--export", "a",
                         "--export", "b"])
    assert mod.main() == 2
    monkeypatch.setattr(sys, "argv",
                        ["risk_sizing_sim.py", "--expo", "a"])
    # size9c rc contract: main() returns the code, never
    # raises SystemExit (the __main__ guard re-raises it);
    # the abbreviated flag still refuses via sys.argv.
    assert mod.main() == 2


def test_risk_calibration_main_none_honours_sys_argv(monkeypatch):
    import risk_calibration as mod
    monkeypatch.setattr(mod, "load_gold_h1", _boom)
    monkeypatch.setattr(sys, "argv",
                        ["risk_calibration.py", "--hel"])
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 2
