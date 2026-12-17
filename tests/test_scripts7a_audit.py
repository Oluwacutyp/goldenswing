"""Scripts round7 slice A (scripts/[a-g]*.py) degenerate audit.

Beyond round6: argv abbreviation + duplicate-flag last-wins (incl.
the argv=None CLI path that bypassed duplicate checks), respelled
ASCII ints, blank explicit paths silently meaning defaults, CLI
argv ignored / rc discarded, lying subclasses + flipping
__float__ in the _fin/_finite_rs copies, forming HTF bars in
family/funnel stacks, hardlink/ancestor/FIFO report write-through
at write time (TOCTOU), respelled secret values, duplicate-key
telegram JSON, impossible breadth/fx verdicts.  Scratch only.
"""
from __future__ import annotations

import ast
import importlib
import json
import os
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))


def _mod(name):
    return importlib.import_module(name)


def _scope():
    return sorted((REPO / "scripts").glob("[a-g]*.py"))


class _LieFloat(float):
    """Stored 1e308, claimed 0.5 via __float__."""

    def __new__(cls):
        return super().__new__(cls, 1e308)

    def __float__(self):
        return 0.5


class _Flip:
    def __init__(self):
        self.n = 0

    def __float__(self):
        self.n += 1
        return 0.5 if self.n == 1 else 1e308


def _block_downstream(mod, monkeypatch, tmp_path):
    """Sentinels so a RED run never starts a real measurement:
    argv refusal must happen before any of these is reached."""
    monkeypatch.chdir(tmp_path)

    def boom(*a, **k):
        raise AssertionError("measurement started")

    for attr in ("load", "_load", "load_frames", "run",
                 "run_horizons", "evaluate_frames",
                 "measure_export", "_ensure_data", "_prepare_work",
                 "_print_coverage", "check_and_start"):
        if hasattr(mod, attr):
            monkeypatch.setattr(mod, attr, boom)
    if hasattr(mod, "missing_backtest_data"):
        monkeypatch.setattr(mod, "missing_backtest_data",
                            lambda *a, **k: ["x"])
    if hasattr(mod, "_load_m1"):
        monkeypatch.setattr(mod, "_load_m1", lambda *a, **k: None)
    obd = getattr(mod, "obd", None)
    if obd is not None:
        monkeypatch.setattr(obd, "load", boom)
    bt = getattr(mod, "bt_full", None)
    if bt is not None:
        monkeypatch.setattr(bt, "missing_backtest_data",
                            lambda *a, **k: ["x"])


# ---------------------------------------------------------- argv exact
def test_every_parser_refuses_abbreviation():
    bad = []
    for path in _scope():
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Attribute) \
                    and node.func.attr == "ArgumentParser":
                kw = {k.arg: k.value for k in node.keywords}
                v = kw.get("allow_abbrev")
                if not (isinstance(v, ast.Constant)
                        and v.value is False):
                    bad.append(f"{path.name}:{node.lineno}")
    assert bad == []


@pytest.mark.parametrize("name,argv", [
    ("alert_demo", ["--hel"]),
    ("anchor_autopsy", ["--hel"]),
    ("command_latency_demo", ["--hel"]),
    ("composition_replay", ["--hel"]),
    ("backtest_full_engine", ["--o", "x"]),
    ("backtest_mt5_full", ["--cov"]),
    ("backtest_range_zones", ["--max", "1"]),
    ("breadth_replay", ["--o", "x"]),
    ("evaluation_report", ["j.jsonl", "--j", "x"]),
    ("gate_evaluation", ["--o", "x"]),
    ("fx_pairs_replay", ["p", "--o", "x"]),
])
def test_abbreviated_flag_is_not_the_flag(name, argv, monkeypatch, tmp_path):
    mod = _mod(name)
    _block_downstream(mod, monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", [name + ".py", *argv])
    with pytest.raises(SystemExit) as ei:
        if name in ("composition_replay", "fx_pairs_replay"):
            mod.main()
        elif name == "command_latency_demo":
            mod.main(argv=argv)
        else:
            mod.main(argv)
    assert ei.value.code == 2


@pytest.mark.parametrize("name,argv", [
    ("backtest_full_engine", ["--out", "a", "--out", "b"]),
    ("backtest_full_engine",
     ["--notify-telegram", "--notify-telegram"]),
    ("backtest_mt5_full", ["--out", "a", "--out=b"]),
    ("backtest_range_zones", ["--max-bars", "1", "--max-bars", "2"]),
    ("breadth_replay", ["--out", "a", "--out", "b"]),
    ("chart_artifact", ["--out", "a", "--out", "b"]),
    ("evaluation_report", ["j", "--json", "a", "--json", "b"]),
    ("gate_evaluation", ["--out", "a", "--out", "b"]),
    ("geometry_variants", ["--out", "a", "--out", "b"]),
    ("autostart_watchdog", ["--gs", "--gs"]),
])
def test_duplicate_flag_never_last_wins(name, argv, monkeypatch, tmp_path):
    mod = _mod(name)
    _block_downstream(mod, monkeypatch, tmp_path)
    try:
        rc = mod.main(argv)
    except SystemExit as ei:
        rc = ei.code
    assert rc == 2


@pytest.mark.parametrize("name,argv", [
    ("family_binding_probe", ["--days", "1", "--days", "2"]),
    ("fib_ext_replay", ["--out", "a", "--out", "b"]),
    ("floor_repair_replay", ["--out", "a", "--out", "b"]),
    ("funnel_seam_expectancy", ["--out", "a", "--out", "b"]),
    ("funnel_seam_replay",
     ["--tmpdir", "a", "--tmpdir", "b", "--out", "c"]),
    ("fx_pairs_replay", ["p", "--out", "a", "--out", "b"]),
])
def test_duplicate_flag_no_arg_main(name, argv, monkeypatch, tmp_path):
    mod = _mod(name)
    _block_downstream(mod, monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", [name + ".py", *argv])
    with pytest.raises(SystemExit) as ei:
        mod.main()
    assert ei.value.code == 2


@pytest.mark.parametrize("name,argv", [
    ("forecast", ["--out", "a", "--out", "b"]),
    ("forecast_horizons", ["--refresh-data", "--refresh-data"]),
    ("forecast_fresh_gate", ["--out", "a", "--out", "b"]),
    ("forecast_fresh_pipeline", ["--export", "a", "--export", "b"]),
])
def test_duplicate_flag_cli_argv_none_path(name, argv, monkeypatch,
                                           tmp_path):
    # __main__ calls main() with argv=None; the duplicate check
    # used to see None and wave sys.argv duplicates through.
    mod = _mod(name)
    _block_downstream(mod, monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", [name + ".py", *argv])
    with pytest.raises(SystemExit) as ei:
        mod.main()
    assert ei.value.code == 2


@pytest.mark.parametrize("name,argv", [
    ("backtest_full_engine", ["--days", "1_0"]),
    ("backtest_full_engine", ["--max-ticks", "١٠"]),
    ("backtest_mt5_full", ["--years", "+3"]),
    ("backtest_range_zones", ["--max-bars", "010"]),
    ("family_binding_probe", ["--days", "1_0"]),
    ("funnel_seam_replay",
     ["--tmpdir", "a", "--out", "b", "--max-steps", "+1"]),
])
def test_respelled_int_flag_refused(name, argv, monkeypatch, tmp_path):
    mod = _mod(name)
    _block_downstream(mod, monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", [name + ".py", *argv])
    with pytest.raises(SystemExit) as ei:
        if name in ("family_binding_probe", "funnel_seam_replay"):
            mod.main()
        else:
            mod.main(argv)
    assert ei.value.code == 2


@pytest.mark.parametrize("name,argv", [
    ("fib_ext_replay", ["--out", ""]),
    ("floor_repair_replay", ["--out", "  "]),
    ("funnel_seam_expectancy", ["--out", ""]),
    ("fx_pairs_replay", ["p", "--out", ""]),
    ("family_binding_probe", ["--tmpdir", ""]),
    ("funnel_seam_replay", ["--tmpdir", "", "--out", "x"]),
    ("funnel_seam_replay", ["--tmpdir", "x", "--out", ""]),
])
def test_blank_explicit_path_not_default(name, argv, monkeypatch, tmp_path):
    mod = _mod(name)
    _block_downstream(mod, monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", [name + ".py", *argv])
    assert mod.main() == 2


def test_mt5_blank_terminal_and_start_refused(monkeypatch, tmp_path):
    mod = _mod("backtest_mt5_full")
    _block_downstream(mod, monkeypatch, tmp_path)
    assert mod.main(["--terminal-path", ""]) == 2
    assert mod.main(["--start", "", "--end", "2026-01-01"]) == 2
    assert mod.main(["--start", "2026-01-01", "--end", " "]) == 2


@pytest.mark.parametrize("name", ["experiment_costgate",
                                  "experiment_salvage"])
def test_costgate_salvage_cli_argv_not_ignored(name, monkeypatch):
    mod = _mod(name)
    called = []
    monkeypatch.setattr(
        mod, "load_ctx_and_candidates",
        lambda: called.append(1) or (_ for _ in ()).throw(
            AssertionError("ran")))
    monkeypatch.setattr(sys, "argv", [name + ".py", "--help"])
    with pytest.raises(SystemExit) as ei:
        mod.main()
    assert ei.value.code == 0
    monkeypatch.setattr(sys, "argv", [name + ".py", "junk"])
    assert mod.main() == 2
    assert called == []



def test_gate_duplicate_tick_file_refused(tmp_path, monkeypatch):
    mod = _mod("gate_evaluation")
    monkeypatch.setattr(mod, "_load_m1", lambda *a, **k: None)
    tick = tmp_path / "t.csv"
    tick.write_text("time,spread\n")
    alias = tmp_path / "alias.csv"
    os.link(tick, alias)
    for second in (tick, tmp_path / "." / "t.csv", alias):
        assert mod.main(["--tick-file", str(tick),
                         "--tick-file", str(second),
                         "--out", str(tmp_path / "v.json")]) == 2


# ------------------------------------------------- lying numeric copies
_FIN_MODS = [
    "anchor_autopsy", "candles_replay", "deadcensus_variants",
    "experiment_body_stop", "experiment_bodybreak_confirm",
    "experiment_candles", "experiment_choch_fvg",
    "experiment_costgate", "experiment_divergence",
    "experiment_engulf_trigger", "experiment_marco_sweep",
    "experiment_mtf_turtle_soup", "experiment_opening_range",
    "experiment_ote_entry", "experiment_retest_entry",
    "experiment_salvage", "experiment_trapsalvage",
    "experiment_trapwalkforward", "experiment_trendline_claims",
    "experiment_v_reversal", "families_hier_variants",
    "family_binding_probe", "floor_repair_replay",
    "funnel_seam_expectancy", "gate_evaluation",
    "geometry_variants",
]


@pytest.mark.parametrize("name", _FIN_MODS)
def test_fin_exact_stored_values_only(name):
    mod = _mod(name)
    assert mod._fin(1.5) == 1.5
    # Stored value or refusal — never the claimed 0.5.
    assert mod._fin(_LieFloat()) in (None, 1e308)
    assert mod._fin(_Flip()) is None
    assert mod._fin(Decimal(1) / 2) is None
    assert mod._fin(Fraction(1, 2)) in (None, 0.5)
    assert mod._fin(10 ** 400) is None  # no OverflowError crash
    assert mod._fin(float("nan")) is None
    if hasattr(mod, "_finite_rs"):
        clean, bad, _cen = mod._finite_rs(
            [1.0, _LieFloat(), _Flip(), Decimal(2), 10 ** 400])
        assert clean == [1.0]
        assert bad == 4


def test_dir_ok_type_name_spoof():
    mod = _mod("funnel_seam_expectancy")
    spoof = type("int64", (), {"__int__": lambda s: 1})()
    assert mod._dir_ok(spoof) is False
    assert mod._dir_ok(1) is True
    assert mod._idx_ok(spoof, 10) is False


def test_net_r_bucket_snapshot_once():
    mod = _mod("funnel_seam_expectancy")
    # Flipping target: validated as one value, measured as another.
    assert mod._net_r_bucket(100.0, 1, _Flip(), 1.0) is None
    assert mod._net_r_bucket(100.0, 1, _LieFloat(), 1.0) in (None, "high_r")
    assert mod._net_r_bucket(100.0, 1, 102.0, 1.0) == "high_r"


# ------------------------------------------------------ forming HTF
def test_family_closed_bars_exclude_forming_htf():
    mod = _mod("family_binding_probe")
    idx = pd.date_range("2026-01-01", periods=8, freq="4h", tz="UTC")
    df = pd.DataFrame({"close": range(8)}, index=idx, dtype=float)
    # Decision 2026-01-01 10:15Z: H4 bar opening 08:00 closes
    # 12:00 — forming, its final close is future data.
    got = mod._closed_bars(
        df, pd.Timestamp("2026-01-01 10:15", tz="UTC"), 400, 240)
    assert got.index[-1] == pd.Timestamp("2026-01-01 04:00",
                                         tz="UTC")
    got = mod._closed_bars(
        df, pd.Timestamp("2026-01-01 12:00", tz="UTC"), 400, 240)
    assert got.index[-1] == pd.Timestamp("2026-01-01 08:00",
                                         tz="UTC")


def test_funnel_seed_excludes_forming_htf():
    mod = _mod("funnel_seam_replay")
    start = pd.Timestamp("2026-01-02 10:00", tz="UTC")
    frames = {}
    for tf, freq in (("H1", "1h"), ("H4", "4h"), ("D1", "1d"),
                     ("M15", "15min"), ("M30", "30min"),
                     ("M5", "5min")):
        idx = pd.date_range("2026-01-01", periods=200, freq=freq,
                            tz="UTC")
        frames[tf] = pd.DataFrame({"close": 1.0}, index=idx)
    seed = mod._seed_frames(frames, start, 400)
    minutes = {"H1": 60, "H4": 240, "D1": 1440, "M15": 15,
               "M30": 30, "M5": 5}
    for tf, df in seed.items():
        assert len(df)
        assert df.index[-1] + pd.Timedelta(
            minutes=minutes[tf]) <= start


def test_composition_load_refuses_corrupt_export(tmp_path,
                                                 monkeypatch):
    mod = _mod("composition_replay")
    monkeypatch.setattr(mod, "EXP", tmp_path)
    good = ("time,open,high,low,close\n"
            "2026-01-01,100,101,99,100\n"
            "2026-01-02,100,101,99,100\n")
    (tmp_path / "mt5-H1-20251201-20261211.csv").write_text(good)
    assert len(mod.load("H1")) == 2
    for bad in (
            good.replace("2026-01-02", "2026-01-01"),  # duplicate
            ("time,open,high,low,close\n"
             "2026-01-02,100,101,99,100\n"
             "2026-01-01,100,101,99,100\n"),  # unsorted
            good.replace(",101,", ",99,", 1),  # high below close
            good.replace("100\n", "NaN\n", 1),
            good.replace("2026-01-02", "2999-01-02"),  # future bar
    ):
        (tmp_path / "mt5-H1-20251201-20261211.csv").write_text(bad)
        with pytest.raises((ValueError, KeyError)):
            mod.load("H1")


def test_family_load_refuses_corrupt_feed(tmp_path, monkeypatch):
    mod = _mod("family_binding_probe")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    head = "ts,open,high,low,close,volume\n"
    rows = ("2026-01-01T00:00:00Z,100,101,99,100,1\n"
            "2026-01-01T01:00:00Z,100,101,99,100,1\n")
    (tmp_path / "data" / "x.csv").write_text(head + rows)
    assert len(mod._load("x.csv")) == 2
    for bad in (rows.replace("01:00", "00:00"),
                rows.replace(",1\n", ",-1\n", 1),
                rows.replace("101", "inf", 1)):
        (tmp_path / "data" / "x.csv").write_text(head + bad)
        with pytest.raises((ValueError, KeyError)):
            mod._load("x.csv")
    victim = tmp_path / "victim.csv"
    victim.write_text(head + rows)
    (tmp_path / "data" / "x.csv").unlink()
    (tmp_path / "data" / "x.csv").symlink_to(victim)
    with pytest.raises((ValueError, KeyError, OSError)):
        mod._load("x.csv")


# ---------------------------------------------------- write-through
_WRITE_MODS = [
    "candle_hier_variants", "candles_replay", "deadcensus_variants",
    "experiment_body_stop", "experiment_bodybreak_confirm",
    "experiment_candles", "experiment_choch_fvg",
    "experiment_costgate", "experiment_engulf_trigger",
    "experiment_hierarchical_entry", "experiment_marco_sweep",
    "experiment_ote_entry", "experiment_retest_entry",
    "families_hier_variants", "family_binding_probe",
    "fib_ext_replay", "floor_repair_replay",
    "funnel_seam_expectancy", "funnel_seam_replay",
    "fx_pairs_replay", "breadth_replay",
    "backtest_full_engine", "backtest_mt5_full",
    "backtest_range_zones",
]


@pytest.mark.parametrize("name", _WRITE_MODS)
def test_write_report_refuses_aliases(name, tmp_path):
    mod = _mod(name)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    hard = tmp_path / "hard.txt"
    os.link(victim, hard)
    assert mod._write_report(hard, "clobber") is False
    link = tmp_path / "link.txt"
    link.symlink_to(victim)
    assert mod._write_report(link, "clobber") is False
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    assert mod._write_report(fifo, "clobber") is False
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    anc = tmp_path / "anc"
    anc.symlink_to(real_dir, target_is_directory=True)
    assert mod._write_report(anc / "out.txt", "clobber") is False
    assert victim.read_text() == "keep"
    assert not (real_dir / "out.txt").exists()
    ok = tmp_path / "ok.txt"
    assert mod._write_report(ok, "report") is True
    assert ok.read_text() == "report"


def test_backtest_wrappers_refuse_hardlinked_report(tmp_path,
                                                    monkeypatch):
    for name in ("backtest", "backtest2", "backtest3", "backtest35",
                 "backtest4", "backtest5", "backtest_aoc"):
        mod = _mod(name)
        victim = tmp_path / f"{name}-victim.md"
        victim.write_text("keep")
        out = tmp_path / f"{name}.md"
        os.link(victim, out)
        called = []
        monkeypatch.setattr(mod, "OUT", out)
        monkeypatch.setattr(mod, "_delegate",
                            lambda argv, c=called: c.append(argv))
        assert mod._main([]) == 2
        assert called == []
        assert victim.read_text() == "keep"


def test_fx_zero_symbols_no_overwrite_rc3(tmp_path, monkeypatch):
    mod = _mod("fx_pairs_replay")
    out = tmp_path / "out.json"
    out.write_text("previous")
    monkeypatch.setattr(sys, "argv",
                        ["fx.py", "p", "--out", str(out)])
    for result in ({"symbols": {}}, {"symbols": "EURUSD"},
                   {"symbols": {"EURUSD": "junk"}}, "junk"):
        monkeypatch.setattr(mod, "measure_export",
                            lambda p, r=result: r)
        assert mod.main() == 3
        assert out.read_text() == "previous"
    monkeypatch.setattr(
        mod, "measure_export",
        lambda p: {"symbols": {"EURUSD": {"n": 1}}})
    assert mod.main() == 0
    assert json.loads(out.read_text())["symbols"]


# ------------------------------------------- impossible / minted data
def test_breadth_json_safe_exact_and_cycle():
    mod = _mod("breadth_replay")
    cyc = {}
    cyc["self"] = cyc
    got = mod._json_safe({"a": _LieFloat(), "b": Decimal(1),
                          "c": 10 ** 400, "d": cyc,
                          1: "int-key", "1": "str-key",
                          "e": [float("inf"), 2.0]})
    text = json.dumps(got, allow_nan=False)
    assert json.loads(text) == got
    assert got["a"] is None and got["b"] is None
    assert got["c"] is None and got["e"] == [None, 2.0]
    # int 1 and str "1" must not mint duplicate JSON keys
    assert list(got).count("1") == 1


def test_breadth_show_impossible_row_not_minted(capsys):
    mod = _mod("breadth_replay")
    mod.show("T", [("x", {"n": 2, "exp": _LieFloat(), "pf": 9.9,
                          "total": 1e308, "h1": 1.0, "n1": 5,
                          "h2": 1.0, "n2": 5})])
    out = capsys.readouterr().out
    assert "n/a" in out and "9.9" not in out


def test_acceptance_secret_value_respellings():
    mod = _mod("acceptance")
    for text in ('{"token": "sekrit123"}',
                 "https://x/?access_token=sekrit123&y=1",
                 "api_key=sekrit123",
                 "t\u043eken=sekrit123",
                 "Authorization: Basic sekrit123",
                 "bot123456:AAsekrit1234567890"):
        assert "sekrit123" not in mod._one_line(text), text
        assert "sekrit123" not in mod._redact({"note": text})["note"]


def test_acceptance_lying_key_not_redaction_bypass():
    mod = _mod("acceptance")

    class LieKey(str):
        def __new__(cls):
            return super().__new__(cls, "token")

        def __str__(self):
            return "note"

    got = mod._redact({LieKey(): "sekrit123"})
    assert "sekrit123" not in json.dumps(got)


def test_telegram_duplicate_key_and_secret_echo():
    mod = _mod("backtest_full_engine")

    class Resp:
        def read(self):
            return (b'{"ok": false, "ok": true,'
                    b' "result": {"message_id": 1}}')

    class Opener:
        def open(self, req, timeout=None):
            return Resp()

    ok, detail = mod._telegram_post(
        "sekrit123", "sendMessage", json_payload={},
        opener=Opener())
    assert ok is False
    assert "sekrit123" not in detail

    class Resp2:
        def read(self):
            return (b'{"ok": false, "description":'
                    b' "bad token sekrit123"}')

    class Opener2:
        def open(self, req, timeout=None):
            return Resp2()

    ok, detail = mod._telegram_post(
        "sekrit123", "sendMessage", json_payload={},
        opener=Opener2())
    assert ok is False and "sekrit123" not in detail
