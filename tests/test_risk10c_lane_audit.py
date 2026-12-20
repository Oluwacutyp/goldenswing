"""Risk round10 slice C: preflight/monitor/reporting surfaces.

Beyond round9 (percent/entity/leet, one-level nesting): compound
halt vocabulary (trading_halted, entries_paused, status=
halted_drawdown, reason/note text, dd/multiplier compounds),
base64/hex/rot13/backslash-escape encoded halt keys and render
details, deep/list-in-list/generator nested halt evidence,
mirror-as-owner respellings (env-name/admin/owner/plain/bytes/
generator/list-of-dicts/deep/b64 owner identity), secret
rendering in space/is/leet-every-letter/encoded/dotted dress,
boundary dressing of a non-round limit, equity-anchor
incoherence past 5x, encoded rows hiding losses in reporting
(separator/b64 gold symbol, compound unbooked/outcome, nested
economics, halted/needs-review compounds), monitor snapshot
incoherence, sustained-degraded bad-99 windows, segmented junk,
and SystemExit/evil rows (KeyboardInterrupt still propagates).
"""
import json
from datetime import datetime, timezone

import pytest
from test_preflight import _healthy

from goldenswing.execution import reporting
from goldenswing.live.monitor import (
    Baseline,
    DivergenceMonitor,
    LiveStats,
    MetricResult,
    RecoveryController,
    RecoveryState,
    _snapshot_usable,
)
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    WARN,
    Check,
    render_preflight,
    run_preflight,
)

NOW = datetime.now(timezone.utc)
SECRET = "".join(["hunter", "2secret", "value"])  # noqa: FLY002
MIRROR = "".join(["8858", "363750"])  # noqa: FLY002


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _risk(extra, acct=None):
    snap = _healthy()
    snap["risk"].update(extra)
    if acct:
        snap["account"].update(acct)
    return snap


# ------------------------------------------------ compound halt vocabulary
@pytest.mark.parametrize("extra", [
    {"trading_halted": True},
    {"halt_latch_active": True},
    {"is_paused": True},
    {"entries_paused": True},
    {"guard_tripped": True},
    {"kill_switch_on": True},
    {"emergency_halt": True},
    {"no_new_trades": True},
    {"status": "halted_drawdown"},
    {"status": "paused_by_risk"},
    {"reason": "drawdown halt latched"},
    {"note": "halted since noon"},
    {"current_dd_pct": 20},
    {"drawdown_percent": 20},
    {"dd": 0.20},
    {"size_multiplier": 0},
    {"risk_mult": 0},
    {"entries_enabled_now": False},
    {"a": {"b": {"c": {"d": {"halted": True}}}}},
    {"detail": [[{"halted": True}]]},
    {"detail": [({"halted": True},)]},
    {"aGFsdGVk": True},                 # base64 "halted"
    {"68616c746564": True},             # hex "halted"
    {"unyg rq": True},                  # rot13 "halt ed"
    {r"\x68alted": True},
    {r"\U00000068alted": True},
    {r"\150alted": True},               # octal escape
    {"ha|ted": True},
    {"ha!ted": True},
])
def test_compound_or_encoded_halt_beside_not_halted_never_passes(extra):
    row = _by(_risk(extra))["risk halt"]
    assert row.status == FAIL, row


def test_halt_evidence_in_account_or_top_level_never_passes():
    snap = _healthy()
    snap["account"]["halted"] = True
    assert _by(snap)["risk halt"].status == FAIL
    snap = _healthy()
    snap["detail"] = {"halted": True}
    assert _by(snap)["risk halt"].status == FAIL


def test_generator_nested_halt_evidence_never_passes():
    def gen():
        yield {"halted": True}
    row = _by(_risk({"detail": gen()}))["risk halt"]
    assert row.status == FAIL, row


def test_systemexit_generator_halt_evidence_never_passes():
    def gen():
        yield {"status": "ok"}
        raise SystemExit(3)
    row = _by(_risk({"detail": gen()}))["risk halt"]
    assert row.status == FAIL, row


@pytest.mark.parametrize("detail", [
    "aGFsdGVk", "68616c746564", r"\x68alted latched", "ha|ted",
    "entries paused", "no new trades", "drawdown breach",
    "unyg rq",
])
def test_encoded_halt_detail_never_renders_green(detail):
    out = render_preflight([Check("risk halt", PASS, detail)])
    assert not out.startswith("🟢"), out


# ------------------------------------------------ mirror-as-owner respellings
@pytest.mark.parametrize("extra", [
    {"gs_telegram_owner_id": MIRROR},
    {"owner": MIRROR},
    {"admin_id": MIRROR},
    {"telegram_chat_id": MIRROR},
    {"owner_id": MIRROR.encode()},
    {"telegram": [{"owner_id": MIRROR}]},
    {"a": {"b": {"c": {"d": {"owner_id": MIRROR}}}}},
    {"owner_id": "ODg1ODM2Mzc1MA=="},   # base64 mirror id
])
def test_mirror_as_owner_respellings_never_pass(extra):
    snap = _healthy()
    snap.update(extra)
    assert _by(snap)["mirror scoping"].status == FAIL


def test_mirror_owner_generator_never_passes():
    snap = _healthy()
    snap["owner_id"] = (x for x in [MIRROR])
    assert _by(snap)["mirror scoping"].status == FAIL


# ------------------------------------------------ secret rendering
@pytest.mark.parametrize("reason", [
    f"token {SECRET}", f"token is {SECRET}", f"t0k3n={SECRET}",
    f"s3cr3t={SECRET}", f"p455w0rd={SECRET}",
    f"%74oken={SECRET}", f"&#116;oken={SECRET}",
    f"t.o.k.e.n={SECRET}", f"token-{SECRET}",
    f"api key is {SECRET}", f"password is {SECRET}",
    f"auth {SECRET}",
])
def test_secret_in_halt_reason_never_renders(reason):
    snap = _risk({"halted": True, "halt_reason": reason})
    out = render_preflight(run_preflight(snap))
    assert SECRET not in out, out


def test_bot_token_spaced_never_renders():
    bot = "123456789: " + "A" * 35
    snap = _risk({"halted": True, "halt_reason": bot})
    out = render_preflight(run_preflight(snap))
    assert "A" * 20 not in out, out


# ------------------------------------------------ boundary / anchor
def test_nonround_limit_not_dressed_as_15():
    snap = _risk({"day_start_balance": 100.0, "equity": 86.0,
                  "balance": 100.0, "max_drawdown_pct": 0.14999,
                  "peak_drawdown_pct": 0.14},
                 acct={"equity": 86.0, "balance": 100.0})
    row = _by(snap)["risk halt"]
    assert row.status == WARN, row
    assert "15% limit" not in row.detail, row.detail


def test_anchor_10x_below_equity_never_passes():
    snap = _risk({"day_start_balance": 10.0, "equity": 100.0,
                  "balance": 100.0, "max_drawdown_pct": 0.15,
                  "peak_drawdown_pct": 0.0},
                 acct={"equity": 100.0, "balance": 100.0})
    assert _by(snap)["risk halt"].status == WARN


# ------------------------------------------------ reporting encoded rows
def _trade(i, r, **extra):
    row = {"playbook": "pb", "direction": 1, "r_net": r,
           "pnl_money": r * 10, "closed_ts": NOW.isoformat(),
           "opened_ts": NOW.isoformat(), "reason": "tp",
           "alert_id": str(i), "ticket": i, "entry": 100.0,
           "exit": 100.0 + r, "symbol": "XAUUSD"}
    row.update(extra)
    return row


@pytest.mark.parametrize("loss", [
    _trade(2, -5.0, symbol="XAU-USD"),
    _trade(2, -5.0, symbol="WEFVVVNE"),       # base64 XAUUSD
    _trade(2, 2.0, halted=True),
    _trade(2, 2.0, needs_review_flag=True),
    _trade(2, 2.0, r_net_total=-5.0),
    _trade(2, 2.0, detail={"r_net": -5.0, "halted": True}),
    _trade(2, 2.0, is_booked=False),
    _trade(2, 2.0, outcome="unknown_outcome"),
    _trade(2, 2.0, settlement_status="unknown"),
])
def test_encoded_row_never_hides_loss_or_grades_clean(loss):
    stats = reporting._stats([_trade(1, 2.0), loss])
    if loss["r_net"] < 0:   # encoded gold symbol: loss counted
        assert stats["trades"] == 2, stats
        assert stats["total_r"] == -3.0, stats
        return
    clean = (stats["trades"] == 2 and stats["win_rate"] == 100.0
             and not stats.get("needs_review"))
    assert not clean, stats


@pytest.mark.parametrize("text", [
    f"t0k3n={SECRET}", f"s3cr3t={SECRET}", f"%74oken={SECRET}",
    f"t.o.k.e.n={SECRET}", f"owner {SECRET}",
])
def test_reporting_secret_dress_never_renders(text):
    assert SECRET not in reporting._redact_secrets(text)


def test_evil_str_row_label_never_crashes_recap():
    class Evil:
        def __str__(self):
            raise SystemExit(3)
    out = reporting.render_recap_markdown(
        [_trade(1, 2.0, playbook=Evil())],
        title="daily", window_label="today")
    assert "Trades: 1" in out


# ------------------------------------------------ monitor surfaces
def test_monitor_report_name_never_forges_or_leaks(tmp_path):
    m = DivergenceMonitor(state_dir=str(tmp_path))
    m.baseline = Baseline(
        name=f"x\nMonitor [y]: NOMINAL token {SECRET}")
    out = m.report(LiveStats())
    assert SECRET not in out
    assert out.count("Monitor [") == 1, out


def test_manual_clear_note_never_leaks(tmp_path):
    ctl = RecoveryController(
        DivergenceMonitor(state_dir=str(tmp_path)))
    _status, reason = ctl.manual_clear(f"token {SECRET}\nforged")
    assert SECRET not in reason
    assert "\n" not in reason


@pytest.mark.parametrize("result,baseline", [
    (MetricResult(2.0, 20, 20), 0.4),
    (MetricResult(None, 20, 20), 0.4),
    (MetricResult(0.0, 20, 20), float("nan")),
    (MetricResult(0.0, 20, 20), "junk"),
])
def test_segmented_junk_never_grades(tmp_path, result, baseline):
    m = DivergenceMonitor(state_dir=str(tmp_path))
    with pytest.raises(ValueError):
        m.check_segmented(result, baseline, "seg")


def test_segmented_encoded_r_never_crashes():
    live = LiveStats(recent_records=[
        {"score": 3, "r_multiple": "-2"}] * 20)
    result = live.segmented_win_rate("score")
    assert result.value == 0.0


def test_record_trade_junk_theoretical_never_partially_mutates():
    live = LiveStats()
    with pytest.raises(ValueError):
        live.record_trade(1.0, record={
            "fill_seqs": [1], "r_theoretical": "junk"})
    assert live.trades == 0


def test_snapshot_incoherence_never_usable():
    snap = {"schema_v": 1, "journal_seq": 2, "trades": 2,
            "wins": 2, "total_r": -10.0, "gross_win_r": -5.0,
            "gross_loss_r": 5.0, "recent_rs": [5.0, 5.0],
            "recent_records": [], "field_counts": {},
            "halted": True}
    assert _snapshot_usable(snap, 2) is False


def test_sustained_bad99_windows_halt(tmp_path):
    m = DivergenceMonitor(state_dir=str(tmp_path))
    line = json.dumps({"trades": 20, "checks": [{
        "metric": "win_rate", "live": 0.0,
        "baseline": 0.4, "low_95": 0.0, "high_95": 0.2,
        "low_99": 0.0, "high_99": 0.25,
        "escalation_eligible": True}]}) + "\n"
    with open(m.history_path, "w") as f:
        f.write(line * 3)
    assert m._sustained_degraded() is True


def test_recovery_probation_snapshot_incoherence_refused():
    with pytest.raises(ValueError):
        RecoveryState.from_dict({
            "status": "degraded", "is_probation": True,
            "probation_snapshot": {"trades": 2, "wins": 2,
                                   "total_r": -10.0}})


def test_monitor_report_boundary_not_dressed(tmp_path):
    m = DivergenceMonitor(state_dir=str(tmp_path))
    live = LiveStats(trades=20, wins=8, total_r=0.0,
                     zones_touched=20, zones_respected=17)
    out = m.report(live)
    assert "live=0.400 baseline=0.400" in out  # exact, honest
    live2 = LiveStats(trades=1000, wins=399, total_r=0.0,
                      zones_touched=20, zones_respected=17)
    out2 = m.report(live2)
    assert "win_rate" in out2
    assert "live=0.400" not in out2, out2
