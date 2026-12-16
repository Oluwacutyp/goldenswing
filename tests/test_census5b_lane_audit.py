"""Census round5 slice B: preflight degenerate shapes rounds
1-5 missed — homoglyph/respelled names, composed lies (each
field sane alone, together impossible), negation respellings,
alias disagreement, exact-duplicate render copies, and
subclass liars whose methods contradict their stored value.
"""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from test_preflight import _healthy

from goldenswing.execution.startup_gate import run_startup_gate
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    WARN,
    Check,
    render_preflight,
    run_preflight,
)

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # Monday
MAGIC = 260101


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def test_healthy_still_all_pass():
    assert all(c.status == PASS for c in run_preflight(_healthy()))


# ---------------------------------------------------------- timeframes
@pytest.mark.parametrize("tf", ["М5", "X9", "m5", "M05", "Ｍ５",
                                "M\u200b5", "M5x"])
def test_unknown_or_respelled_tf_never_passes(tf):
    snap = _healthy()
    snap["expected_tfs"] = [tf]
    snap["frame_bars"] = {tf: 500}
    assert _by(snap)["timeframes"].status == FAIL, tf


def test_known_tf_roster_still_passes():
    snap = _healthy()
    snap["expected_tfs"] = ["M1", "M3", "MN1", "W1"]
    snap["frame_bars"] = {tf: 500 for tf in snap["expected_tfs"]}
    assert _by(snap)["timeframes"].status == PASS


# -------------------------------------------------------------- warmup
def test_warm_homoglyph_copies_fail():
    snap = _healthy()
    snap["warm_report"] = [
        {"playbook": "pb1", "warmed": True},
        {"playbook": "рb1", "warmed": True},      # Cyrillic er
        {"playbook": "pb\u200b2", "warmed": True},
        {"playbook": "pb2", "warmed": True}]
    assert _by(snap)["warmup"].status == FAIL


@pytest.mark.parametrize("row", [
    {"playbook": "pb", "warmed": True, "bars": 0},
    {"playbook": "pb", "warmed": True, "bars": "500"},
    {"playbook": "pb", "warmed": True,
     "reason": "H1 frame unavailable"},
    {"playbook": "pb", "warmed": True, "clock": "X9"},
    {"playbook": "pb", "warmed": True, "formation_tf": "М15"},
])
def test_warmed_row_contradicting_itself_fails(row):
    snap = _healthy()
    snap["warm_report"] = [row]
    assert _by(snap)["warmup"].status == FAIL, row


def test_warm_real_row_shape_still_passes():
    snap = _healthy()
    snap["warm_report"] = [{
        "playbook": "pb", "clock": "M15", "formation_tf": "H1",
        "bars": 500, "signals": 0, "warmed": True, "reason": ""}]
    assert _by(snap)["warmup"].status == PASS


def test_warm_count_above_registry_total_fails():
    snap = _healthy()  # registry total 65
    snap["warm_report"] = [{"playbook": f"pb{i}", "warmed": True}
                           for i in range(200)]
    assert _by(snap)["warmup"].status == FAIL


# ---------------------------------------------------------------- risk
def _risk(snap, **over):
    base = {"day_start_balance": 100.0, "equity": 99.0,
            "max_drawdown_pct": 0.15, "peak_drawdown_pct": 0.01}
    base.update(over)
    snap["risk"].update(base)
    snap["account"]["equity"] = base["equity"]
    return snap


def test_peak_past_limit_current_above_clear_threshold_fails():
    # Latch fires at 15%, clears only below 10%: peak 20% with
    # current drawdown 12% and no halt is impossible state.
    snap = _risk(_healthy(), equity=88.0, peak_drawdown_pct=0.20)
    assert _by(snap)["risk halt"].status == FAIL


def test_peak_below_current_drawdown_is_inconsistent():
    snap = _risk(_healthy(), equity=88.0, peak_drawdown_pct=0.0)
    assert _by(snap)["risk halt"].status != PASS


def test_peak_recovered_below_clear_threshold_still_passes():
    snap = _risk(_healthy(), equity=99.0, peak_drawdown_pct=0.20)
    assert _by(snap)["risk halt"].status == PASS


@pytest.mark.parametrize("peak", [float("nan"), "0.2", -0.1, True])
def test_peak_corrupt_present_never_passes(peak):
    snap = _risk(_healthy(), peak_drawdown_pct=peak)
    assert _by(snap)["risk halt"].status != PASS


@pytest.mark.parametrize("limit", [0.99, 0.51, 0.001])
def test_drawdown_limit_disabling_guard_never_passes(limit):
    snap = _risk(_healthy(), max_drawdown_pct=limit)
    assert _by(snap)["risk halt"].status != PASS


def test_not_halted_with_halt_causes_fails():
    snap = _healthy()
    snap["risk"].update(halt_causes=["drawdown"],
                        halt_reason="drawdown halt")
    assert _by(snap)["risk halt"].status == FAIL


def test_risk_equity_disagreeing_with_account_never_passes():
    snap = _risk(_healthy())          # risk equity 99
    snap["account"]["equity"] = 10.0  # account says 10
    assert _by(snap)["risk halt"].status != PASS


# ------------------------------------------------- mirror / telegram
def test_recipient_unicode_digits_never_pass():
    snap = _healthy()
    snap["alert_recipients"] = ["8٨٥٨٣٦٣٧٥٠"]
    assert _by(snap)["mirror scoping"].status == WARN


def test_sender_custom_default_mode_never_passes():
    # "custom" is only the runner's getattr default for a sender
    # with no mode at all — delivery is unproven, never PASS.
    snap = _healthy()
    snap["sender_modes"] = ["custom"]
    assert _by(snap)["telegram"].status == WARN


def test_sender_live_plus_outbox_warns():
    snap = _healthy()
    snap["sender_modes"] = ["live", "outbox"]
    assert _by(snap)["telegram"].status == WARN


# ------------------------------------------------------------ autostart
@pytest.mark.parametrize("line", [
    ("GoldenSwing: kill switch present (mt5_KILL) — owner stop "
     "is sticky, not starting"),
    "devon: alive — liveness confirmed",
    "DEVON: alive — liveness confirmed",
    "tasks unregistered",
    "tasks deregistered, watchdog present",
    "watchdog isn't running, tasks present",
    "tasks not-present",
    "watchdog offline, tasks present",
    "watchdog inactive, tasks present",
    "supervisor terminated, tasks present",
    "tasks present but watchdog dеad",       # Cyrillic e
    "tasks present but watchdog de\u200bad",
    "ｔａｓｋｓ present but watchdog dead",  # fullwidth tasks
    "tasks present, watchdog never started",
    ("GoldenSwing: dead (no pid) but crash-loop backoff — "
     "not starting this tick"),
])
def test_autostart_negation_respellings_fail(line):
    snap = _healthy()
    snap["autostart"]["last_line"] = line
    assert _by(snap)["autostart"].status == FAIL, line


def test_autostart_recovery_and_alive_lines_still_pass():
    for line in (
            "GoldenSwing: alive — liveness confirmed",
            ("GoldenSwing: was dead — started detached (pid 42) "
             "watchdog supervisor"),
            "tasks present"):
        snap = _healthy()
        snap["autostart"]["last_line"] = line
        assert _by(snap)["autostart"].status == PASS, line


def test_autostart_stale_stamp_without_now_clock_warns():
    snap = _healthy()
    snap["autostart"]["last_line"] = \
        "2020-01-01T00:00:00+00:00 tasks present"
    assert _by(snap)["autostart"].status == WARN


# ------------------------------------------- export_fx / registry
def test_export_fx_parse_error_beside_parse_ok_fails():
    snap = _healthy()
    snap["export_fx"]["parse_error"] = "boom"
    assert _by(snap)["export_fx"].status == FAIL


def test_registry_executing_all_with_disabled_fails():
    snap = _healthy()  # 65/65 executing
    snap["registry"]["disabled"] = ["pb1"]
    assert _by(snap)["registry"].status == FAIL


def test_registry_disabled_homoglyph_copies_fail():
    snap = _healthy()
    snap["registry"].update(executing=63,
                            disabled=["alpha", "аlpha"])
    assert _by(snap)["registry"].status == FAIL


# -------------------------------------------------------------- account
def test_account_margin_aliases_disagreeing_warn():
    snap = _healthy()
    snap["account"].update(margin_free=10.0, free_margin=52.79)
    assert _by(snap)["account"].status == WARN


def test_account_balance_lie_beside_full_free_margin_warns():
    # Free margin == equity means no open position, so balance
    # must equal equity; 99999 beside 52.79 is a fabricated read.
    snap = _healthy()
    snap["account"].update(balance=99999.0, margin_free=52.79)
    assert _by(snap)["account"].status == WARN
    snap = _healthy()
    snap["account"].update(balance=52.79, margin_free=52.79)
    assert _by(snap)["account"].status == PASS


def test_account_sub_cent_equity_never_passes():
    snap = _healthy()
    snap["account"]["equity"] = 1e-9
    assert _by(snap)["account"].status != PASS


# --------------------------------------------------------------- render
def test_render_exact_duplicate_pass_copies_never_green():
    text = render_preflight([Check("account", PASS, "demo")] * 9)
    assert text.startswith("🔴")
    assert "duplicate" in text


# ------------------------------------------------------- subclass liars
class _EvilDict(dict):
    def get(self, key, default=None):
        return {"halted": False, "consecutive_losses": 0,
                "max_consecutive_losses": 6}.get(key, default)


class _EvilInt(int):
    def __lt__(self, other):
        return False

    def __gt__(self, other):
        return False


class _EvilStr(str):
    def strip(self, *args):
        return "zzz"

    def lower(self):
        return "zzz"


class _EvilList(list):
    def __iter__(self):
        return iter(["live"])


def test_subclass_liars_never_pass():
    snap = _healthy()
    snap["risk"] = _EvilDict(halted=True, consecutive_losses=99,
                             max_consecutive_losses=6)
    assert _by(snap)["risk halt"].status != PASS

    snap = _healthy()
    snap["frame_bars"]["M5"] = _EvilInt(-5)
    assert _by(snap)["timeframes"].status != PASS

    snap = _healthy()
    snap["warm_report"] = [
        {"playbook": _EvilStr("pb1"), "warmed": True},
        {"playbook": "pb1", "warmed": True}]
    assert _by(snap)["warmup"].status != PASS

    snap = _healthy()
    snap["sender_modes"] = _EvilList(["outbox"])
    assert _by(snap)["telegram"].status != PASS

    snap = _EvilDict()
    snap.update(_healthy())
    snap["risk"] = {"halted": True, "halt_reason": "x",
                    "consecutive_losses": 9,
                    "max_consecutive_losses": 6}
    checks = run_preflight(snap)
    assert any(c.status == FAIL for c in checks)


# ------------------------------------------- composed live rehearsal
def _frames():
    def frame(last_open, freq):
        idx = pd.date_range(end=last_open, periods=5, freq=freq,
                            tz="UTC")
        return pd.DataFrame({"close": [4000.0] * 5}, index=idx)
    return {"H1": frame("2026-12-14 11:00", "h"),
            "H4": frame("2026-12-14 08:00", "4h"),
            "D1": frame("2026-12-13 00:00", "D")}


def _gate(tmp_path, lines, positions):
    journal = tmp_path / "mt5_journal.jsonl"
    journal.write_text("".join(line + "\n" for line in lines))
    executor = SimpleNamespace(
        positions=lambda symbol=None: positions)
    return run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=MAGIC,
        executor=executor, frames=_frames(), now=NOW)


def _pos(ticket=111):
    return SimpleNamespace(ticket=ticket, magic=MAGIC,
                           volume=0.01, symbol="XAUUSD")


def test_composed_owner_shapes(tmp_path):
    # Qualified candidate: healthy preflight green AND gate ready.
    checks = run_preflight(_healthy())
    assert render_preflight(checks).startswith("🟢")
    verdict = _gate(tmp_path, [], [_pos(ticket=222)])
    assert verdict.ready is True, verdict.headline

    # Halt latched: preflight red with the numbers, never green.
    snap = _healthy()
    snap["risk"].update(
        halted=True, halt_reason="drawdown halt",
        halt_causes=["drawdown"], day_start_balance=30.92,
        equity=24.0, peak_drawdown_pct=0.224,
        max_drawdown_pct=0.15)
    snap["account"]["equity"] = 24.0
    text = render_preflight(run_preflight(snap))
    assert text.startswith("🔴")
    assert "HALT LATCHED" in text and "24.00" in text

    # Journal-closed + broker-open: preflight alone cannot see
    # positions, so the composed startup must block at the gate
    # even with a green preflight beside it.
    close = json.dumps({"type": "close", "ticket": 111})
    verdict = _gate(tmp_path, [close], [_pos(ticket=111)])
    assert verdict.ready is False, verdict.headline
