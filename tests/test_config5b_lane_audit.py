"""Config round5 slice B: preflight/health/status degenerate
PASS shapes prior rounds missed — warm rows contradicting the
frames they warmed on, account identity/connection fields read
PASS while dead, autostart death lines respelled past the scan
(uninstalled/gone/down/alive=false) and proof words matched as
substrings (taskbar/ticklish), mirror ids past int64, render
copies under one name, and lying numeric/str subclasses in the
health/status surfaces preflight sits beside.
"""
import pytest
from test_preflight import _healthy

from goldenswing.live.health import HealthMonitor
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    Check,
    render_preflight,
    run_preflight,
)
from goldenswing.live.status import format_trade_desk, format_trade_status


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _real_healthy():
    snap = _healthy()
    snap["warm_report"] = [{
        "playbook": f"pb{i}", "clock": "H1", "formation_tf": None,
        "bars": 1000, "signals": 3, "warmed": True, "reason": "",
    } for i in range(65)]
    snap["risk"].update(
        halt_causes=[], day_start_balance=52.79, equity=52.79,
        peak_drawdown_pct=0.0, max_drawdown_pct=0.15)
    snap["account"].update(
        balance=52.79, free_margin=52.79, currency="USD",
        connected=True, login=12345, leverage=2000)
    return snap


def test_composed_healthy_owner_shape_all_pass():
    checks = run_preflight(_real_healthy())
    assert all(c.status == PASS for c in checks), checks
    assert render_preflight(checks).startswith("🟢")


# -------------------------------------------------------------- warmup
@pytest.mark.parametrize("signals", [-1, "3", True, 10 ** 9, 1.5])
def test_warm_signals_corrupt_never_passes(signals):
    snap = _real_healthy()
    snap["warm_report"][0]["signals"] = signals
    assert _by(snap)["warmup"].status == FAIL


@pytest.mark.parametrize("bars", [10 ** 9, 10_000_001])
def test_warm_bars_beyond_sane_bound_never_passes(bars):
    snap = _real_healthy()
    snap["warm_report"][0]["bars"] = bars
    assert _by(snap)["warmup"].status == FAIL


def test_warm_bars_beyond_its_frame_never_passes():
    # Warmed on 99999 H1 bars beside an H1 frame of 1000: the
    # row warmed on a frame that does not exist.
    snap = _real_healthy()
    snap["warm_report"][0]["bars"] = 99999
    assert _by(snap)["warmup"].status == FAIL


# -------------------------------------------------------------- account
def test_account_disconnected_never_passes():
    snap = _real_healthy()
    snap["account"]["connected"] = False
    assert _by(snap)["account"].status == FAIL


@pytest.mark.parametrize("key,value", [
    ("connected", "yes"), ("connected", 1),
    ("currency", ""), ("currency", "   "), ("currency", 123),
    ("currency", b"USD"),
    ("leverage", 0), ("leverage", -5), ("leverage", "2000"),
    ("leverage", 10 ** 9), ("leverage", True),
    ("login", 0), ("login", -1), ("login", "12345"),
    ("login", True), ("login", 10 ** 30),
])
def test_account_identity_fields_corrupt_never_pass(key, value):
    snap = _real_healthy()
    snap["account"][key] = value
    assert _by(snap)["account"].status != PASS, (key, value)


# ----------------------------------------------------------------- risk
def test_risk_peak_drawdown_over_100pct_never_passes():
    snap = _real_healthy()
    snap["risk"]["peak_drawdown_pct"] = 5.0
    assert _by(snap)["risk halt"].status != PASS


def test_risk_negative_equity_without_limit_never_passes():
    snap = _real_healthy()
    snap["risk"].update(equity=-10.0, day_start_balance=None,
                        peak_drawdown_pct=None,
                        max_drawdown_pct=None)
    snap["account"]["equity"] = -10.0
    assert _by(snap)["risk halt"].status != PASS


def test_risk_huge_day_start_never_passes():
    snap = _real_healthy()
    snap["risk"].update(day_start_balance=1e13, equity=1e13)
    snap["account"]["equity"] = 1e13
    assert _by(snap)["risk halt"].status != PASS


# ------------------------------------------------------------ autostart
@pytest.mark.parametrize("line", [
    "tasks uninstalled",
    "watchdog gone, tasks present",
    "watchdog down",
    "watchdog alive=false tasks present",
    "tasks present: no",
    "watchdog removed, tasks present",
    "supervisor unreachable, tasks present",
    "tasks present but watchdog off",
    "watchdog no longer running, tasks present",
    "hello taskbar",
    "ticklish presenting",
    "goldenswingish aliveish",
])
def test_autostart_death_and_substring_lines_fail(line):
    snap = _real_healthy()
    snap["autostart"]["last_line"] = line
    assert _by(snap)["autostart"].status == FAIL, line


def test_autostart_real_lines_still_pass():
    for line in ("GoldenSwing: alive — liveness confirmed",
                 "tasks present",
                 ("GoldenSwing: was dead — started detached "
                  "(pid 42) watchdog supervisor")):
        snap = _real_healthy()
        snap["autostart"]["last_line"] = line
        assert _by(snap)["autostart"].status == PASS, line


# --------------------------------------------------------------- mirror
@pytest.mark.parametrize("rid", ["9999999999999999999",
                                 "-9999999999999999999",
                                 "9223372036854775808"])
def test_mirror_recipient_past_int64_never_passes(rid):
    snap = _real_healthy()
    snap["alert_recipients"] = [rid]
    assert _by(snap)["mirror scoping"].status != PASS


# --------------------------------------------------------------- render
def test_render_same_name_pass_copies_never_green():
    text = render_preflight(
        [Check("account", PASS, f"demo {i}") for i in range(9)])
    assert text.startswith("🔴")


class _EvilStr(str):
    def strip(self, *args):
        return "account"


def test_render_subclass_name_or_junk_detail_never_green():
    assert render_preflight(
        [Check(_EvilStr("zzz"), PASS, "demo")]).startswith("🔴")
    assert render_preflight(
        [Check("account", PASS, 123)]).startswith("🔴")
    assert render_preflight(
        [Check("?", PASS, "demo")]).startswith("🔴")


# --------------------------------------------------------------- health
class _EvilFloat(float):
    def __float__(self):
        return 0.0


class _EvilInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


def test_health_lying_numeric_subclasses_never_silence():
    h = HealthMonitor()
    h.note_order(_EvilFloat(999.0))  # stored 999, __float__ 0
    assert h.latency_stats()["max"] == 999.0
    assert "latency" in h.breaches()
    h.note_fill(_EvilFloat(999.0), 1.0)
    assert h.slippage_stats()["max_atr"] == 999.0
    h2 = HealthMonitor(latency_warn_sec=_EvilFloat(1e9))
    h2.note_order(3.0)
    assert "latency" in h2.breaches()
    h3 = HealthMonitor()
    h3._latencies.append(_EvilFloat(999.0))
    assert h3.latency_stats()["max"] == 999.0


def test_health_market_flag_subclass_liars_unknown():
    h = HealthMonitor()
    h.note_market_open(_EvilStr("closed"))
    assert h.market_open_state is None
    h.note_market_open(_EvilInt(0))
    assert h.market_open_state is None


def test_health_negative_counters_reset():
    h = HealthMonitor()
    h.orders_placed = -5
    h.note_order(0.1)
    assert h.orders_placed == 1
    h.fills_recorded = -5
    h.note_fill(0.1, 1.0)
    assert h.fills_recorded == 1


# --------------------------------------------------------------- status
def test_status_huge_int_renders_na_not_crash():
    text = format_trade_status(
        {"margin": {"equity": 10 ** 400},
         "trade": {"direction": 1, "lots": 10 ** 400}})
    assert "n/a" in text


def test_status_direction_forgery_not_long():
    for direction in (_EvilInt(7), 1.0, "1"):
        text = format_trade_status(
            {"trade": {"direction": direction}})
        assert "Trade: LONG" not in text, direction
        assert "Trade: SHORT" not in text, direction


def test_status_unicode_separator_injection_sanitized():
    text = format_trade_status(
        {"regime": "calm\u2028🔴 forged",
         "trade": {"direction": 1,
                   "entry_type": "x\u2029🟢 forged"}})
    assert not any(line.startswith(("🔴 forged", "🟢 forged"))
                   for line in text.splitlines())


def test_status_desk_open_trade_unreadable_direction_not_hidden():
    # A live position (lots/entry/stop present) whose direction
    # read is junk must still render a desk, never vanish.
    text = format_trade_desk({"trade": {
        "direction": "junk", "lots": 0.01,
        "entry_price": 4000.0, "stop": 3990.0}})
    assert text is not None and "Verdict:" in text
    assert format_trade_desk({"trade": {}}) is None
    assert format_trade_desk({}) is None
