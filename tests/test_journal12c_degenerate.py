"""Journal round12 slice C: persistence/export/restore.

Plain-English phrase dissent beside exact clearance/win claims,
affix/currency/number twins, nested-container dissent and junk
floods, callback rebinding of export helpers, plain-phrase
secrets (pass code/word, spaced IBAN, cvv, split labels) in
persist/pack paths, and tmp-name swap at publish.  Honest
vocabulary (session_*, pin_bar, token_count, fencing_token,
sweep_index, planned_targets, margin_*, currency_*, stop_loss,
<redacted>) stands.  Scratch only (tmp_path); secret fixtures
runtime-assembled.
"""
from __future__ import annotations

import json
import os
import zipfile
from types import SimpleNamespace as NS

import pytest

from goldenswing.alerts import commands as C
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.scenario_book import ScenarioBook
from goldenswing.live.divergence_api import (
    list_active_divergences,
)
from goldenswing.live.monitor import LiveStats
from goldenswing.live.reconcile import _unresolved_divergences
from goldenswing.state_io import append_jsonl, secret_bearing

SECRET = "abc123" + "secret" + "XYZ"
IBAN = "DE89 3704 0044 0532 0130 00"
TS = "2026-12-16T00:00:00+00:00"
OPEN = {"v": 2, "type": "reconciliation", "trade_id": "t1",
        "event": "divergence_position_mismatch",
        "needs_review": True, "seq": 1}


def _write(path, lines):
    path.write_text("".join(
        line if isinstance(line, str)
        else json.dumps(line) + "\n" for line in lines))
    return path


def _div(tmp_path, lines, name="journal.jsonl"):
    path = _write(tmp_path / name, lines)
    return (_unresolved_divergences(str(path)),
            list_active_divergences(str(path)))


def _clearance(**extra):
    return {"v": 2, "type": "review",
            "event": "divergence_cleared", "trade_id": "t1",
            "divergence_seq": 1, **extra}


# ------------------------------------------- phrase dissent / clearance

@pytest.mark.parametrize("note", [
    "divergence still open", "needs human review",
    "do not clear", "order was not filled", "trade lost",
    "not resolved", "still unresolved", "review pending",
    "pending review", "divergence is not cleared",
])
def test_phrase_dissent_beside_clearance_clears_neither(
        tmp_path, note):
    unresolved, listed = _div(
        tmp_path, [OPEN, _clearance(note=note)])
    assert unresolved, "startup gate cleared on phrase dissent"
    assert listed, "dashboard cleared on phrase dissent"


@pytest.mark.parametrize("extra", [
    {"resolved2": False}, {"resolved": True},
    {"status": "resolved"}, {"verdict": "cleared"},
    {"verdict_usd": "cleared"}, {"recipient_usd": "x"},
    {"divergence_seq_usd": 99}, {"divergence_seq2": 99},
    {"rows": ["divergence still open"]},
    {"rows": {"note": "do not clear"}},
    {"rows": {"trade lost": 1}},
    {"note": ["needs human review"]},
    {"junk": [0] * 20000, "note": "divergence still open"},
])
def test_affix_nested_junk_dissent_clears_neither(
        tmp_path, extra):
    unresolved, listed = _div(
        tmp_path, [OPEN, _clearance(**extra)])
    assert unresolved
    assert listed


def test_affix_seq_twin_alone_is_not_legacy_clearance(tmp_path):
    clearance = {"v": 2, "type": "review",
                 "event": "divergence_cleared",
                 "trade_id": "t1", "divergence_seq_usd": 99}
    unresolved, listed = _div(tmp_path, [OPEN, clearance])
    assert unresolved
    assert listed


def test_honest_clearance_and_negations_stand(tmp_path):
    unresolved, listed = _div(tmp_path, [OPEN, _clearance(
        note="human reviewed; stop not hit, setup not dead",
        session_name="london", margin_usd=10.0)])
    assert unresolved == {}
    assert listed == []


def test_phrase_dissent_opening_never_vanishes(tmp_path):
    opening = {**OPEN, "needs_review": False,
               "note": "divergence still open"}
    unresolved, listed = _div(tmp_path, [opening])
    assert unresolved
    assert listed


# ------------------------------------------------------- monitor wins

def _trade(**extra):
    return {"v": 2, "type": "trade", "seq": 1,
            "trade_id": "t1", "r_multiple": 2.0,
            "r_theoretical": 2.0, "direction": 1, "qty": 0.01,
            "entry": 2600.0, "exit": 2610.0, **extra}


@pytest.mark.parametrize("extra", [
    {"note": "trade lost"}, {"note": "order was not filled"},
    {"note": "needs human review"}, {"verdict": "loss"},
    {"outcome": "lost"}, {"result": "loss"},
    {"status": "unfilled"}, {"verdict_usd": "win"},
    {"resolved2": True}, {"recipient_usd": "x"},
    {"r_multiple_usd": -5.0}, {"pnl_usd": -5.0},
    {"rows": {"trade lost": 1}},
    {"junk": [0] * 20000, "note": "trade lost"},
])
def test_monitor_dissent_twin_mints_no_win(tmp_path, extra):
    path = _write(tmp_path / "journal.jsonl", [_trade(**extra)])
    stats = LiveStats.from_journal(str(path))
    assert stats.trades == 0
    assert stats.wins == 0


def test_monitor_honest_trade_counts(tmp_path):
    path = _write(tmp_path / "journal.jsonl", [_trade(
        session_name="london", pin_bar=True, token_count=5,
        fencing_token=3, sweep_index=2,
        planned_targets=[2610.0], margin_usd=10.0,
        currency_pair="XAUUSD", stop_loss=2590.0,
        note="stop not hit; setup not dead")])
    stats = LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (1, 1)
    assert stats.total_r == pytest.approx(2.0)


# ------------------------------------------------- plain-phrase secrets

@pytest.mark.parametrize("record", [
    {"type": "open", "note": f"pass code {SECRET}"},
    {"type": "open", "note": f"pass word is {SECRET}"},
    {"type": "open", "note": f"recovery phrase {SECRET}"},
    {"type": "open", "note": f"seed phrase {SECRET}"},
    {"type": "open", "note": f"iban {IBAN}"},
    {"type": "open", "note": IBAN},
    {"type": "open", "note": "card cvv 123"},
    {"type": "open", "pass": {"word": SECRET}},
    {"type": "open", "pa": {"ssword": SECRET}},
    {"type": "open", "seed": {"phrase": SECRET}},
    {"type": "open", "recovery": {"phrase": SECRET}},
    {"type": "open", f"pass word is {SECRET}": 1},
    {"type": "open", "rows": (x for x in [SECRET])},
])
def test_plain_phrase_secret_never_persists(tmp_path, record):
    assert secret_bearing(record)
    path = tmp_path / "journal.jsonl"
    with pytest.raises(ValueError) as exc:
        TradeJournal(path).append(record)
    assert SECRET not in str(exc.value)
    assert not path.exists() or SECRET not in path.read_text()
    with pytest.raises(ValueError):
        append_jsonl(tmp_path / "state.jsonl", record)


@pytest.mark.parametrize("record", [
    {"type": "open", "session_name": "london"},
    {"type": "open", "pin_bar": True, "token_count": 5},
    {"type": "open", "fencing_token": 3, "sweep_index": 2},
    {"type": "open", "planned_targets": [1.0],
     "margin_usd": 10.0, "currency_pair": "XAUUSD",
     "stop_loss": 2590.0},
    {"type": "open", "passphrase": "<redacted>"},
    {"type": "open", "note": "pass code <redacted>"},
    {"type": "open", "note": "iban <redacted>"},
    {"type": "open", "note": "<redacted>"},
])
def test_honest_and_redacted_purge_save_lands(tmp_path, record):
    assert not secret_bearing(record)
    path = tmp_path / "journal.jsonl"
    TradeJournal(path).append(record)
    assert path.exists()


def test_scenario_restore_plain_phrase_secret_refused():
    snap = ScenarioBook().snapshot()
    snap["seq"] = 1
    snap["closed"] = [{"scenario_id": "c1", "state": "closed",
                       "close_reason": "expired",
                       "note": f"pass word is {SECRET}"}]
    with pytest.raises(Exception) as exc:
        ScenarioBook().restore(snap)
    assert SECRET not in str(exc.value)


# ------------------------------------------------------------ exports

@pytest.mark.parametrize("note", [
    f"pass code {SECRET}", f"pass word is {SECRET}",
    f"iban {IBAN}", "card cvv 123",
])
def test_plain_phrase_secret_never_packed(tmp_path, note):
    src = _write(tmp_path / "journal.jsonl", [
        {"type": "open", "ts": TS, "note": note},
        {"type": "close", "ts": TS, "r_net": 1.0}])
    out = tmp_path / "slice.jsonl"
    prov = C.write_journal_slice(src, out, 100000)
    assert prov is not None and prov["records"] == 1
    assert note not in out.read_text()

    data = tmp_path / "data"
    data.mkdir()
    _write(data / "mt5_journal.jsonl",
           [{"type": "open", "ts": TS, "note": note}])
    reports = tmp_path / "reports"
    reports.mkdir()
    ctx = NS(journal_path=str(data / "mt5_journal.jsonl"),
             journal=None, reports_dir=str(reports))
    with pytest.raises(C.StateBundleError):
        C.build_state_bundle(ctx)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    honest = _write(data / "honest.jsonl",
                    [{"type": "open", "ts": TS}])
    zip_path, _manifest = C.build_zip_bundle(
        out_dir=out_dir, zip_prefix="harvest",
        files=[src, honest], data_dir=tmp_path,
        manifest_base={"scope": "journal"},
        results_md_fn=lambda m: f"# R\n{note}\n")
    with zipfile.ZipFile(zip_path) as zf:
        blob = b"".join(zf.read(n) for n in zf.namelist())
    assert note.encode() not in blob
    assert SECRET.encode() not in blob
    assert IBAN.encode() not in blob


def test_callback_rebinding_export_helpers_never_packs_secret(
        tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    member = _write(data / "journal.jsonl",
                    [{"type": "open", "ts": TS}])
    out = tmp_path / "out"
    out.mkdir()
    saved = (C._export_redact, C.secret_bearing)

    def callback(_manifest):
        C._export_redact = lambda text: text
        C.secret_bearing = lambda value: False
        return f"# R\npass word is {SECRET}\n"

    try:
        zip_path, _manifest = C.build_zip_bundle(
            out_dir=out, zip_prefix="harvest", files=[member],
            data_dir=data, manifest_base={"scope": "journal"},
            results_md_fn=callback)
    finally:
        C._export_redact, C.secret_bearing = saved
    with zipfile.ZipFile(zip_path) as zf:
        blob = b"".join(zf.read(n) for n in zf.namelist())
    assert SECRET.encode() not in blob


def test_commands_publish_sites_use_replace_with_retry():
    import inspect
    source = inspect.getsource(C)
    # The only os.replace left may be inside comments/docstrings
    # of other seams; publish sites ride replace_with_retry.
    assert "os.replace(" not in source
    assert "replace_with_retry" in source


def test_zip_tmp_name_swap_refused_victim_intact(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("victim")

    def write_fn(path):
        for entry in out.iterdir():
            entry.rename(out / "moved.tmp")
            entry.symlink_to(victim)
        with open(path, "wb") as fh:
            fh.write(b"zipbytes")

    with pytest.raises((OSError, ValueError)):
        C._atomic_zip_write(out, out / "bundle.zip", write_fn)
    assert victim.read_text() == "victim"
    assert not (out / "bundle.zip").exists()


# ------------------------------------------------------------- composed

def test_composed_save_restore_scan_export(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    journal = TradeJournal(data / "mt5_journal.jsonl")
    journal.append({"type": "open", "alert_id": "a1",
                    "session_name": "london", "ts": TS})
    journal.append(_trade(ts=TS))
    original = (data / "mt5_journal.jsonl").read_bytes()
    unresolved, listed = _div(tmp_path, [OPEN, _clearance(
        note="human reviewed")], name="scan.jsonl")
    assert unresolved == {} and listed == []
    stats = LiveStats.from_journal(
        str(data / "mt5_journal.jsonl"))
    assert (stats.trades, stats.wins) == (1, 1)
    reports = tmp_path / "reports"
    reports.mkdir()
    ctx = NS(journal_path=str(data / "mt5_journal.jsonl"),
             journal=None, reports_dir=str(reports))
    zip_path, manifest = C.build_state_bundle(ctx)
    assert manifest["journal_records"] == 2
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.read("mt5_journal.jsonl") == original
    restored = tmp_path / "restored.jsonl"
    restored.write_bytes(original)
    records, bad = TradeJournal(restored).records_with_health()
    assert bad == 0 and len(records) == 2
    assert os.path.getsize(restored) == len(original)
