"""Scripts9 slice-C audit: state/paper/ops scripts, new shapes.

Angles not pinned by scripts8c: strict pre-read bypasses that
still quarantine the risk state (absurd int token, deep nesting,
lone surrogate), a secret-shaped reset rationale journaled
whole, gap-through limit fills minting R at a price the bar
never traded, type-dressed zone direction, future/foreign-scale
FVG bars, NaN/inf/bool R summaries, respelled sizing-export
floats, forged install states, exit codes the OS truncates to
0, paper summaries dressing failure/secret keys as success,
silent chart-summary truncation, compact source symlink/dash
and damaged-line duplicate seq, latency records leaking extra
secret fields through a symlinked ancestor, and CoW caller
immutability on the forecast-note path.  Scratch dirs only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

HEADER = "ts,open,high,low,close\n"


def _csv(tmp_path, text, name="bars.csv"):
    path = tmp_path / name
    path.write_text(text)
    return path


# ---------------------------------------------------- risk_reset
@pytest.mark.parametrize("text", [
    # Absurd int token: the strict pre-read bounded floats but
    # not ints, so RiskGuards quarantined (moved) the state —
    # the halt cleared by running reset, file gone (8c shape,
    # new spelling).
    '{"halted": true, "x": ' + "9" * 4000 + "}",
    '{"halted": true, "x": ' + "[" * 200 + "1" + "]" * 200 + "}",
    ('{"halted": true, "halt_causes": ["consecutive_losses"],'
     ' "halt_reason": "\\ud800x"}'),
])
def test_risk_reset_strict_preread_bypasses_untouched(
        tmp_path, text):
    import risk_reset as rr

    state = tmp_path / "state.json"
    state.write_text(text)
    rc = rr.main(["--reason", "operator reviewed",
                  "--state", str(state),
                  "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 2
    assert state.read_text() == text
    assert not (tmp_path / "j.jsonl").exists()
    assert not list(tmp_path.glob("*.corrupt"))


def test_risk_reset_secret_reason_refused_before_clear(
        tmp_path, capsys):
    # A telegram-token-shaped rationale was journaled whole:
    # the journal redactor knows token= but not the bare
    # bot-token shape.  Refuse before clearing anything.
    import risk_reset as rr

    state = tmp_path / "state.json"
    state.write_text(json.dumps(
        {"halted": True,
         "halt_causes": ["consecutive_losses"],
         "halt_reason": "streak"}))
    journal = tmp_path / "j.jsonl"
    secret = "123456789:AAE" + "a" * 32
    rc = rr.main(["--reason", f"bot {secret} leaked",
                  "--state", str(state),
                  "--journal", str(journal)])
    assert rc == 2
    assert json.loads(state.read_text())["halted"] is True
    assert not journal.exists()
    assert secret not in capsys.readouterr().out


def test_risk_reset_dash_journal_refused(tmp_path, monkeypatch):
    import risk_reset as rr

    monkeypatch.chdir(tmp_path)
    state = tmp_path / "state.json"
    state.write_text(json.dumps(
        {"halted": True,
         "halt_causes": ["consecutive_losses"],
         "halt_reason": "streak"}))
    # feed11c: redacted argparse refusal raises SystemExit(2)
    # instead of returning 2; dash journal still refused.
    with pytest.raises(SystemExit) as exc:
        rr.main(["--reason", "operator reviewed",
                 "--state", str(state), "--journal", "-"])
    assert exc.value.code == 2
    assert not (tmp_path / "-").exists()
    assert json.loads(state.read_text())["halted"] is True


# ------------------------------------------------- exit dressing
def test_live_runner_exit_code_not_truncated_to_zero():
    import live_runner as lr

    # 256 & 0xFF == 0 at the OS: a failure verdict dressed as
    # success for cron/systemd.  Out-of-range is unreadable.
    assert lr._exit_code(256) == 1
    assert lr._exit_code(-1) == 1
    assert lr._exit_code(2 ** 31) == 1
    assert lr._exit_code(255) == 255


def _paper_main(monkeypatch, modname, summary):
    import importlib

    mod = importlib.import_module(modname)
    if modname == "paper_live":
        class FakeRunner:
            def __init__(self, cfg):
                pass

            def run_paper_once(self, feed):
                return summary

        monkeypatch.setattr(mod, "LiveRunner", FakeRunner)
        monkeypatch.setattr(mod, "MultiOandaFeed",
                            lambda cfg: object())
    else:
        monkeypatch.setattr(mod, "build_runner", lambda: SimpleNamespace(
            run_paper_once=lambda *a, **k: summary))
        monkeypatch.setattr(mod, "OandaFeed",
                            lambda cfg: object())
    return mod.main(["--once"])


GOOD_SUMMARY = {
    "bars": 3, "signals": 1, "alerts": 1, "executed": 0,
    "shadow": 1, "gated": 0, "stale_polls": 0,
    "hierarchy_blocked": 0, "paper_balance": 10000.0,
    "performance": {"overall": {"trades": 0, "total_r": 0.0}},
}


@pytest.mark.parametrize("modname",
                         ["paper_live", "paper_live_exness"])
@pytest.mark.parametrize("summary", [
    {"error": "feed dead", "bars": 0},
    {**GOOD_SUMMARY, "token": "SECRETVALUE"},
    {**GOOD_SUMMARY, "paper_balance": float("nan")},
    {**GOOD_SUMMARY, "bars": True},
    {},
])
def test_paper_summary_failure_not_success(
        monkeypatch, capsys, modname, summary):
    rc = _paper_main(monkeypatch, modname, summary)
    assert rc == 1
    assert "SECRETVALUE" not in capsys.readouterr().out


@pytest.mark.parametrize("modname",
                         ["paper_live", "paper_live_exness"])
def test_paper_summary_good_shape_rc0(monkeypatch, modname):
    assert _paper_main(monkeypatch, modname,
                       dict(GOOD_SUMMARY)) == 0


# ------------------------------------------------------ FVG bars
BAD_SCALE_CSVS = {
    "future": HEADER
    + "2999-01-01T00:00:00+00:00,10,11,9,10\n"
    + "2999-01-02T00:00:00+00:00,10,11,9,10\n",
    "epsilon_price": HEADER
    + "2020-01-01T00:00:00+00:00,1e-300,1e-299,1e-301,1e-300\n",
    "huge_price": HEADER
    + "2020-01-01T00:00:00+00:00,1e308,1.5e308,9e307,1e308\n",
    "foreign_jump": HEADER
    + "2020-01-01T00:00:00+00:00,10,11,9,10\n"
    + "2020-01-02T00:00:00+00:00,100000,100001,99999,100000\n",
}


@pytest.mark.parametrize("name", sorted(BAD_SCALE_CSVS))
def test_fvg_loaders_refuse_future_and_foreign_scale(
        tmp_path, name):
    import test_fvg_confluence as conf
    import test_fvg_entry_ab as ab
    import test_fvg_htf as htf
    import test_tier1_veto as tier1

    path = _csv(tmp_path, BAD_SCALE_CSVS[name])
    for loader in (conf.load_ohlc, ab.load_ohlc,
                   htf.load_h1, tier1.load_h1):
        with pytest.raises(ValueError):
            loader(path)


def _flat_bars(n=80, px=100.0):
    return [px] * n, [px + 1] * n, [px - 1] * n, [px] * n


def test_fvg_simulate_gap_through_limit_mints_no_r():
    # Touch bar gaps to 50, never trades the 100 limit edge,
    # closes through the zone; recovery next bars booked
    # +1.5R from a fill at a price that never traded.
    import test_fvg_entry_ab as ab

    o, h, low, c = _flat_bars()
    o[20], h[20], low[20], c[20] = 50.0, 51.0, 49.0, 50.0
    for i in range(21, 30):
        o[i], h[i], low[i], c[i] = 105.0, 106.0, 104.0, 105.0
    zone = SimpleNamespace(direction=1, top=100.0, bottom=90.0)
    assert ab.simulate([(zone, 20)], o, h, low, c, "limit") == []


@pytest.mark.parametrize("zone,idx", [
    (SimpleNamespace(direction="1", top=100.0, bottom=90.0), 20),
    (SimpleNamespace(direction=True, top=100.0, bottom=90.0), 20),
    (SimpleNamespace(direction=1, top=Decimal(100),
                     bottom=90.0), 20),
    (SimpleNamespace(direction=1, top=90.0, bottom=100.0), 20),
    (SimpleNamespace(direction=1, top=100.0, bottom=90.0), 9999),
    (SimpleNamespace(direction=1, top=100.0, bottom=90.0), 20.0),
])
def test_fvg_simulate_type_dress_refused(zone, idx):
    import test_fvg_entry_ab as ab

    o, h, low, c = _flat_bars()
    with pytest.raises(ValueError):
        ab.simulate([(zone, idx)], o, h, low, c, "limit")


@pytest.mark.parametrize("rs", [
    [float("nan")], [float("inf"), -1.0], [True, False],
    ["1.5"], [1e308, 1e308],
])
def test_fvg_summarize_degenerate_r_refused(rs, capsys):
    import test_fvg_entry_ab as ab

    with pytest.raises(ValueError):
        ab.summarize("x", rs)
    assert "inf" not in capsys.readouterr().out


def test_fvg_resample_mismatched_and_dressed_refused():
    import test_fvg_htf as htf
    import test_tier1_veto as tier1

    for mod in (htf, tier1):
        with pytest.raises(ValueError):
            mod.resample(["t"] * 3, [1, 2], [2, 3], [0, 1],
                         [1, 2], 2)
        with pytest.raises(ValueError):
            mod.resample(["t"] * 4, ["a"] * 4, ["b"] * 4,
                         ["c"] * 4, ["d"] * 4, 2)


def test_fvg_htf_run_buf_mult_dress_refused():
    import test_fvg_htf as htf

    o, h, low, c = _flat_bars()
    for bad in [(Decimal("0.5"),), ("0.5",), (True,),
                (float("nan"),), (-1.0,), (1e9,)]:
        with pytest.raises(ValueError):
            htf.run("X", o, h, low, c, buf_mults=bad)


# -------------------------------------------------- risk sizing
def _export(tmp_path, mutate=None, name="exp.csv"):
    from datetime import datetime, timedelta, timezone

    base = datetime(2020, 1, 1, tzinfo=timezone.utc)
    rows = [f"{(base + timedelta(hours=i)).isoformat()},"
            "100,101,99,100" for i in range(300)]
    if mutate:
        rows[250] = mutate(rows[250])
    path = tmp_path / name
    path.write_text("time,open,high,low,close\n"
                    + "\n".join(rows) + "\n")
    return path


@pytest.mark.parametrize("mutate", [
    lambda r: r.replace(",100,", ",1_00,", 1),
    lambda r: r.replace(",100,", ",١٠٠,", 1),
    lambda r: r + ",EXTRA",
    lambda r: "",
    lambda r: r.replace("100", "100000").replace(
        "101", "100001").replace("99", "99999"),
], ids=["underscore", "unicode", "extra", "blank", "jump"])
def test_risk_sizing_export_respellings_refused(
        tmp_path, mutate):
    import risk_sizing_sim as rs

    with pytest.raises(ValueError):
        rs.r_stream(_export(tmp_path, mutate))


def test_risk_sizing_ancestor_symlink_refused(tmp_path):
    import risk_sizing_sim as rs

    real = tmp_path / "real"
    real.mkdir()
    path = _export(real)
    os.symlink(real, tmp_path / "linkdir")
    with pytest.raises(ValueError):
        rs.r_stream(tmp_path / "linkdir" / path.name)


def test_risk_sizing_variant_and_hist_dress():
    import risk_sizing_sim as rs

    with pytest.raises(ValueError):
        rs.frac("flat_00.5", [], 1000, 1000, 0)
    with pytest.raises((TypeError, ValueError)):
        rs.frac(type("S", (str,), {})("flat_1"),
                [], 1000, 1000, 0)
    with pytest.raises(ValueError):
        rs.kelly_fast("1" * 30)


# ------------------------------------------------------ install
def test_install_forged_gs_skipped_absent_not_success(
        monkeypatch):
    # skipped-absent is Devon-only in self_install; a forged
    # GoldenSwing skipped-absent read as a healthy install
    # while GS was never provisioned.
    import install_gs_autostart as inst

    monkeypatch.setattr(inst.lib, "is_windows_platform",
                        lambda: True)
    monkeypatch.setattr(inst.lib, "opted_out", lambda: False)
    monkeypatch.setattr(
        inst.lib, "self_install",
        lambda jd, force=True: {"GoldenSwing": "skipped-absent",
                                "Devon": "present"})
    assert inst.install() == 1
    monkeypatch.setattr(
        inst.lib, "self_install",
        lambda jd, force=True: {"GoldenSwing": "present",
                                "Devon": "skipped-absent"})
    assert inst.install() == 0


# ------------------------------------------------- chart / demo
def test_chart_summary_silent_truncation_refused(tmp_path):
    import chart_artifact as ca

    with pytest.raises(ValueError):
        ca._write_summary(tmp_path / "a.json",
                          {"x": [1] * 2000})
    assert not (tmp_path / "a.json").exists()
    with pytest.raises(ValueError):
        ca._write_summary(
            tmp_path / "b.json",
            {f"k{i}": i for i in range(300)})
    assert not (tmp_path / "b.json").exists()
    with pytest.raises(argparse.ArgumentTypeError):
        ca._path_arg("-")


def test_alert_forecast_note_type_dress_and_cow():
    import alert_demo as ad
    import numpy as np

    for bad in ("0.7", Decimal("0.7"), np.bool_(True)):
        probs = pd.DataFrame({"ens_up": [0.1, 0.5, 0.9]},
                             index=[1, 2, 3], dtype=object)
        probs.loc[2, "ens_up"] = bad
        sig = SimpleNamespace(index=2, direction=1)
        assert ad.forecast_note_for(sig, probs) is None
    # CoW rehearsal: caller frame byte-identical after the
    # composed read (owner box read-only crash shape).
    with pd.option_context("mode.copy_on_write", True):
        probs = pd.DataFrame({"ens_up": [0.1, 0.5, 0.9]},
                             index=[1, 2, 3])
        before = probs.copy(deep=True)
        note = ad.forecast_note_for(
            SimpleNamespace(index=2, direction=1), probs)
        assert note is not None and note.prob_direction == 0.5
        pd.testing.assert_frame_equal(probs, before)


def test_latency_records_no_secret_extra_no_ancestor_link(
        tmp_path):
    import command_latency_demo as cld

    journal = tmp_path / "j.jsonl"
    journal.write_text(json.dumps({
        "type": "command_latency", "command": "/status",
        "outcome": "answered", "latency_s": 0.1,
        "token": "SECRETVALUE"}) + "\n")
    recs = cld._latency_records(journal)
    assert recs and "SECRETVALUE" not in json.dumps(recs)
    os.symlink(tmp_path, tmp_path / "linkdir")
    assert cld._latency_records(
        tmp_path / "linkdir" / "j.jsonl") == []


# ------------------------------------------------------- compact
def test_compact_source_symlink_and_dash_refused(
        tmp_path, monkeypatch):
    import compact_journal as cj

    src = tmp_path / "src.jsonl"
    src.write_text('{"seq":1,"type":"open"}\n')
    os.symlink(src, tmp_path / "link.jsonl")
    assert cj.main([str(tmp_path / "link.jsonl"),
                    str(tmp_path / "out.jsonl"),
                    "--cutoff", "2020-06-01"]) == 2
    assert not (tmp_path / "out.jsonl").exists()
    monkeypatch.chdir(tmp_path)
    assert cj.main([str(src), "-", "--cutoff",
                    "2020-06-01"]) == 2
    assert not (tmp_path / "-").exists()


def test_compact_damaged_duplicate_seq_refused(tmp_path):
    # A damaged line carrying a duplicate seq was kept and
    # the chain reported clean — compaction laundering a
    # duplicate-seq journal under a warning.
    import compact_journal as cj

    src = tmp_path / "src.jsonl"
    src.write_text(
        '{"seq":1,"type":"open"}\n'
        '{"seq":1,"type":"open","x":NaN}\n'
        '{"seq":2,"type":"open"}\n')
    dst = tmp_path / "out.jsonl"
    assert cj.main([str(src), str(dst),
                    "--cutoff", "2020-06-01"]) == 2
    assert not dst.exists()


def test_compact_type_separator_respell_is_damaged(tmp_path,
                                                    capsys):
    import compact_journal as cj

    src = tmp_path / "src.jsonl"
    src.write_text(
        '{"seq":1,"type":"open"}\n'
        '{"seq":2,"type":"book.judgment",'
        '"ts":"2020-01-01"}\n')
    dst = tmp_path / "out.jsonl"
    assert cj.main([str(src), str(dst),
                    "--cutoff", "2020-06-01"]) == 0
    assert "damaged" in capsys.readouterr().out
    assert "book.judgment" in dst.read_text()


# ---------------------------------------------- paper / confluence
def test_paper_mtf_dash_and_ancestor_csv_refused(tmp_path):
    import paper_mtf12_shadow as pm

    assert pm._out_refusal(Path("-")) is not None
    real = tmp_path / "real"
    real.mkdir()
    csv = real / "in.csv"
    csv.write_text("x")
    os.symlink(real, tmp_path / "linkdir")
    with pytest.raises(ValueError):
        pm.run_shadow(
            csv_path=tmp_path / "linkdir" / "in.csv",
            journal_path=tmp_path / "j.jsonl")


def test_paper_report_and_confluence_dash_refused(
        tmp_path, monkeypatch):
    import paper_report as pr
    import run_confluence_book as rcb

    monkeypatch.chdir(tmp_path)
    (tmp_path / "-").write_text('{"type":"open"}\n')
    with pytest.raises(SystemExit):
        pr.main(["-"])
    assert rcb._journal_refusal(Path("-"), True) is not None
    # Canary comparison: bool/Decimal claiming the anchor
    # numbers is not the anchor reproducing.
    assert rcb._close(True, 1) is False
    assert rcb._close(Decimal("28.92"), 28.92) is False
