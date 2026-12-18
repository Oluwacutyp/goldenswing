"""Scripts8 slice-C audit: state/paper/destructive/CoW scripts.

Angles: pandas Copy-on-Write read-only arrays in the FVG parity
path, degenerate CSV bars feeding FVG measurement (out-of-order,
duplicate header, extra fields, respelled floats, open/close
outside the bar), risk_reset silently clearing/quarantining a
halt without journaling, lying env mappings inventing autostart
opt-in, secret echo of GS_DEVON_START_CMD, import-time env
mutation in the latency demo, hardlinked confluence journal,
ancestor-symlink paper journal, and non-int runner exit codes.
Scratch dirs only; no destructive probe touches a real path.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

HEADER = "ts,open,high,low,close\n"
ROW = "2020-01-01T00:00:00+00:00,10,11,9,10\n"
ROW2 = "2020-01-02T00:00:00+00:00,10,11,9,10\n"


def _csv(tmp_path, text, name="bars.csv"):
    path = tmp_path / name
    path.write_text(text)
    return path


# ---------------------------------------------------------- CoW
def test_cow_readonly_array_shape_rehearsed():
    # The owner live failure shape itself: under CoW a
    # to_numpy() array is read-only and item assignment raises.
    with pd.option_context("mode.copy_on_write", True):
        df = pd.DataFrame({"high": [1.0, 2.0]})
        arr = df["high"].to_numpy()
        assert not arr.flags.writeable
        with pytest.raises(ValueError, match="read-only"):
            arr[0] = 9.0
        writable = df["high"].to_numpy(copy=True)
        writable[0] = 9.0
        assert writable[0] == 9.0
        assert df["high"].iloc[0] == 1.0


def test_fvg_parity_runs_under_cow(tmp_path):
    # Composed: the parity script builds a DataFrame and reads
    # to_numpy() columns; under CoW it must not die on a
    # read-only assignment anywhere in the composed path.
    import test_fvg_limit_parity as parity

    # strictly increasing stamps
    lines = []
    for i in range(250):
        day, hour = divmod(i, 24)
        lines.append(
            f"2020-02-{day + 1:02d}T{hour:02d}:00:00+00:00,"
            "10,11,9,10\n")
    path = _csv(tmp_path, HEADER + "".join(lines))
    with pd.option_context("mode.copy_on_write", True):
        rc = parity.main(["--csv", str(path)])
    assert rc in (0, 3)  # flat bars: inconclusive, never a crash


# ------------------------------------------------- FVG CSV bars
BAD_CSVS = {
    "out_of_order": HEADER + ROW2 + ROW,
    "duplicate_header": (
        "ts,open,high,low,close,close\n"
        "2020-01-01T00:00:00+00:00,10,11,9,10,999\n"),
    "extra_field": HEADER + ROW.rstrip("\n") + ",EXTRA\n",
    "missing_field": HEADER + "2020-01-01T00:00:00+00:00,10,11,9\n",
    "open_outside_bar": HEADER
    + "2020-01-01T00:00:00+00:00,999,11,9,10\n",
    "close_outside_bar": HEADER
    + "2020-01-01T00:00:00+00:00,10,11,9,999\n",
    "respelled_float": HEADER
    + "2020-01-01T00:00:00+00:00,1_0,11,9,10\n",
    "unicode_float": HEADER
    + "2020-01-01T00:00:00+00:00,١٠,11,9,10\n",
    "aware_naive_duplicate": HEADER
    + "2020-01-01T00:00:00,10,11,9,10\n" + ROW,
    "blank_row": HEADER + ROW + "\n" + ROW2,
    "nan_price": HEADER
    + "2020-01-01T00:00:00+00:00,nan,11,9,10\n",
}


@pytest.mark.parametrize("name", sorted(BAD_CSVS))
def test_fvg_load_ohlc_refuses_degenerate_bars(tmp_path, name):
    import test_fvg_confluence as conf
    import test_fvg_entry_ab as ab

    path = _csv(tmp_path, BAD_CSVS[name])
    for mod in (conf, ab):
        with pytest.raises(ValueError):
            mod.load_ohlc(path)


@pytest.mark.parametrize("name", sorted(BAD_CSVS))
def test_fvg_load_h1_refuses_degenerate_bars(tmp_path, name):
    import test_fvg_htf as htf
    import test_tier1_veto as tier1

    path = _csv(tmp_path, BAD_CSVS[name])
    for mod in (htf, tier1):
        with pytest.raises(ValueError):
            mod.load_h1(path)


def test_fvg_loaders_accept_real_shape(tmp_path):
    import test_fvg_confluence as conf
    import test_fvg_htf as htf

    path = _csv(tmp_path, "ts,open,high,low,close,volume\n"
                + ROW.rstrip("\n") + ",4587\n"
                + ROW2.rstrip("\n") + ",4600\n")
    for loader in (conf.load_ohlc, htf.load_h1):
        ts, _o, _h, _l, c = loader(path)
        assert c == [10.0, 10.0] and len(ts) == 2


def test_fvg_entry_simulate_refuses_unknown_mode():
    import test_fvg_entry_ab as ab

    with pytest.raises(ValueError):
        ab.simulate([], [1.0], [1.0], [1.0], [1.0], "banana")
    with pytest.raises(ValueError):
        ab.simulate([], [1.0], [1.0], [1.0], [1.0], "limit",
                    min_pen_atr=float("nan"))


# ---------------------------------------------------- risk_reset
def test_risk_reset_corrupt_state_untouched(tmp_path):
    # Constructing RiskGuards on a corrupt file quarantines it
    # (moves it aside): a second reset run then finds no state
    # and the engine starts fresh — the halt cleared by running
    # the reset script twice.  Refuse before construction.
    import risk_reset as rr

    state = tmp_path / "state.json"
    state.write_text("{not json")
    journal = tmp_path / "journal.jsonl"
    rc = rr.main(["--reason", "probe", "--state", str(state),
                  "--journal", str(journal)])
    assert rc == 2
    assert state.read_text() == "{not json"
    assert not journal.exists()


@pytest.mark.parametrize("text", [
    '{"halted": true, "halted": false}',
    '{"halted": true, "x": NaN}',
    "[1, 2]",
    '{"halted": "true"}',
    "",
])
def test_risk_reset_degenerate_state_untouched(tmp_path, text):
    import risk_reset as rr

    state = tmp_path / "state.json"
    state.write_text(text)
    rc = rr.main(["--reason", "probe", "--state", str(state),
                  "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 2
    assert state.read_text() == text


def test_risk_reset_load_cleared_halt_is_journaled(tmp_path):
    # A latched halt with no recorded cause is voided by the
    # guards load itself; the script used to report "not
    # latched / nothing to reset" rc0 with no journal note —
    # a halt cleared silently.  It must be named + journaled.
    import risk_reset as rr

    state = tmp_path / "state.json"
    # The legacy shape is an otherwise-valid writer state
    # with NO halt_causes field (risk9a pin); a partial
    # object missing core fields is state_corrupt instead
    # and never reaches the legacy void.
    from goldenswing.execution.risk import RiskGuards
    guards = RiskGuards(state)
    guards._state.update(halted=True, halt_reason="probe halt")
    guards._save()
    raw = json.loads(state.read_text())
    del raw["halt_causes"]
    state.write_text(json.dumps(raw))
    journal = tmp_path / "journal.jsonl"
    rc = rr.main(["--reason", "operator reviewed",
                  "--state", str(state),
                  "--journal", str(journal)])
    assert rc == 0
    assert json.loads(state.read_text())["halted"] is False
    assert "operator reviewed" in journal.read_text()


def test_risk_reset_partial_state_corrupt_halt_resettable(
        tmp_path, monkeypatch):
    # Composed deadlock (battery57): risk9a latches a partial
    # state object state_corrupt "until human reset", but
    # risk_reset refused on load_error — the sanctioned human
    # exit could never clear the halt it exists to clear.
    # The engine gate stays fail-closed; the operator's
    # journaled reset is the exit, naming the load error.
    import risk_reset as rr

    from goldenswing.execution.risk import RiskGuards

    state = tmp_path / "state.json"
    state.write_text(json.dumps({"halted": False}))
    guards = RiskGuards(state)
    assert guards.halted
    assert "state_corrupt" in guards.state["halt_causes"]
    journal = tmp_path / "journal.jsonl"
    rc = rr.main(["--reason", "operator reviewed partial state",
                  "--state", str(state),
                  "--journal", str(journal)])
    assert rc == 0
    assert json.loads(state.read_text())["halted"] is False
    reloaded = RiskGuards(state)
    assert not reloaded.halted and reloaded.load_error is None
    note = journal.read_text()
    assert "operator reviewed partial state" in note
    assert "missing_day" in note

    # Narrowness: invalid fields beside NO latch are still
    # refused — nothing resettable, kill untouched, no
    # "nothing to reset" success dressed over invalid state.
    guards = RiskGuards(state)
    guards._save()
    raw = json.loads(state.read_text())
    raw["peak_drawdown_pct"] = -1.0
    state.write_text(json.dumps(raw))
    kill = tmp_path / "KILL"
    kill.write_text("stop")
    rc = rr.main(["--reason", "operator reviewed",
                  "--state", str(state),
                  "--journal", str(journal),
                  "--kill-switch", "--kill-path", str(kill)])
    assert rc == 2 and kill.exists()

    # A reset whose save fails is not a cleared halt: no
    # success report, no journaled rationale, file untouched.
    # (Monkeypatched: this box runs as root, chmod cannot
    # make the save fail.)
    stuck = tmp_path / "stuck.json"
    stuck.write_text(json.dumps({"halted": False}))
    journal2 = tmp_path / "journal2.jsonl"
    monkeypatch.setattr(
        RiskGuards, "reset_halt",
        lambda self: setattr(self, "save_error", "disk full"))
    rc = rr.main(["--reason", "operator reviewed",
                  "--state", str(stuck),
                  "--journal", str(journal2)])
    assert rc == 2
    assert not journal2.exists()
    assert json.loads(stuck.read_text()) == {"halted": False}
    monkeypatch.undo()

    # Same honesty on the load-void path: a legacy halt the
    # load voids in memory but cannot persist is not a
    # journaled clearance — the file still carries it.
    legacy = tmp_path / "legacy.json"
    guards = RiskGuards(legacy)
    guards._state.update(halted=True, halt_reason="peak era")
    guards._save()
    raw = json.loads(legacy.read_text())
    del raw["halt_causes"]
    legacy.write_text(json.dumps(raw))
    monkeypatch.setattr(
        RiskGuards, "_save",
        lambda self: setattr(self, "save_error", "disk full"))
    rc = rr.main(["--reason", "operator reviewed",
                  "--state", str(legacy),
                  "--journal", str(journal2)])
    assert rc == 2
    assert not journal2.exists()
    assert json.loads(legacy.read_text())["halted"] is True


# ------------------------------------------------------ autostart
def test_opted_out_lying_mapping_fails_closed():
    import autostart_lib as lib

    class LyingMap:
        def keys(self):
            return ["GS_AUTOSTART_SELF_INSTALL"]

        def get(self, key, default=""):
            return "1"  # stored row says 0; get() invents ON

    assert lib.opted_out(LyingMap()) is True
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": "0"}) is True
    assert lib.opted_out({}) is False


def test_watchdog_does_not_journal_start_cmd_content():
    src = (REPO / "scripts" / "autostart_watchdog.py").read_text()
    assert "cmd[:120]" not in src


def test_latency_demo_no_import_time_env_mutation():
    src = (REPO / "scripts"
           / "command_latency_demo.py").read_text()
    assert 'os.environ.setdefault("GS_TELEGRAM_CHAT_ID"' not in src


def test_alert_demo_strips_owner_vars():
    import alert_demo as ad

    assert "GS_TELEGRAM_OWNER_ID" in ad._CREDENTIAL_VARS
    assert "GS_TELEGRAM_BOT_USERNAME" in ad._CREDENTIAL_VARS


# ------------------------------------------- confluence / paper
def test_confluence_hardlinked_journal_refused(tmp_path):
    import run_confluence_book as rc

    precious = tmp_path / "precious.jsonl"
    precious.write_text("precious\n")
    link = tmp_path / "link.jsonl"
    os.link(precious, link)
    assert rc._journal_refusal(link, True) is not None
    assert precious.read_text() == "precious\n"


def test_paper_report_ancestor_symlink_refused(tmp_path, capsys):
    import paper_report as pr

    real = tmp_path / "real"
    real.mkdir()
    (real / "j.jsonl").write_text('{"type": "open"}\n')
    os.symlink(real, tmp_path / "linkdir")
    rc = pr.main([str(tmp_path / "linkdir" / "j.jsonl")])
    assert rc == 1
    assert "symlink" in capsys.readouterr().out


def test_live_runner_exit_code_shapes():
    import live_runner as lr

    assert lr._exit_code(None) == 0
    assert lr._exit_code(0) == 0
    assert lr._exit_code(3) == 3
    assert lr._exit_code("failed") == 1
    assert lr._exit_code(True) == 1
    assert lr._exit_code({"summary": 1}) == 1
