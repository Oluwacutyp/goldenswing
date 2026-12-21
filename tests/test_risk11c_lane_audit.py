"""Risk round11 slice C: preflight/monitor/reporting/reset.

Beyond round10 (compound/encoded halt vocabulary): plain-English
synonyms/plurals/verb compounds/reversed/small-caps/double-encoded
halt and loss vocabulary, Decimal/Fraction hair at the 15% halt and
10% clear lines, lying containers (deque/mappingproxy/subclasses/
bytes evidence), mirror-as-owner synonym/plural/double-encoded
respellings, new secret dress (plurals, passphrase/access-key,
filler words, reversed keywords), foreign-scale anchors/balances,
and risk_reset refusing to call halt evidence "nothing to reset".
Honest PASS vocabulary is pinned beside every expansion.
"""
import base64
import json
from collections import deque
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pytest
import risk_reset
from test_preflight import _healthy

from goldenswing.execution import reporting
from goldenswing.live.monitor import (
    DivergenceMonitor,
    LiveStats,
    MetricResult,
    RecoveryController,
    Status,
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


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _risk(extra, acct=None):
    snap = _healthy()
    snap["risk"].update(extra)
    if acct:
        snap["account"].update(acct)
    return snap


# ------------------------------------------------ synonym halt vocabulary
@pytest.mark.parametrize("extra", [
    {"sidelined": True}, {"grounded": True}, {"benched": True},
    {"shutdown": True}, {"shut_down": True},
    {"turned_off": True}, {"switched_off": True},
    {"deactivated": True}, {"barred": True}, {"banned": True},
    {"forbidden": True}, {"prohibited": True},
    {"disallowed": True}, {"revoked": True},
    {"terminated": True}, {"dormant": True}, {"inert": True},
    {"quarantined": True}, {"mothballed": True},
    {"blacklisted": True}, {"vetoed": True},
    {"pause_entries": True}, {"entry_pause": True},
    {"stop_trading": True}, {"cease_trading": True},
    {"block_entries": True}, {"deny_entries": True},
    {"no_entries": True}, {"entries_off": True},
    {"trading_off": True}, {"off_switch": True},
    {"stoppages": True}, {"suspensions": True},
    {"lockdowns": True}, {"freezes": True},
    {"shutdowns": True}, {"detlah": True}, {"desuap": True},
    {"dekcolb": True},
    {_b64(_b64("halted")): True},
    {_b64("68616c746564"): True},
    {_b64("halted").encode().hex(): True},
    {"ꜱɪᴅᴇʟɪɴᴇᴅ": True},
    {"status": "sidelined"}, {"status": "shutdown"},
    {"status": "off"}, {"status": "barred"},
    {"status": b"halted"}, {"reason": b"halted since noon"},
    {"detail": b'{"halted": true}'},
    {"note": _b64(_b64("halted"))},
    {"note": "engine sidelined by risk"},
    {"losing_streak": 6}, {"losses_in_a_row": 6},
    {"straight_losses": 6}, {"loss_streak": 6},
    {"consecutive_loss_count": 6},
    {"open_positions": 4}, {"position_count": 5},
    {"positions_open": 4},
    {"detail": deque([{"halted": True}])},
    {"detail": MappingProxyType({"halted": True})},
    {"detail": type("L", (list,), {})([{"halted": True}])},
    {"detail": type("T", (tuple,), {})([{"halted": True}])},
])
def test_synonym_or_double_encoded_halt_never_passes(extra):
    row = _by(_risk(extra))["risk halt"]
    assert row.status == FAIL, row


def test_honest_vocabulary_still_passes():
    snap = _risk({
        "stop_loss": 2.6, "take_profit": 5.0,
        "halt_cleared_note": "cleared on recovery at equity 56.14",
        "open_positions": 3, "losing_streak": 1,
        "day_start_balance": 100.0, "equity": 99.0,
        "balance": 100.0, "max_drawdown_pct": 0.15,
        "peak_drawdown_pct": 0.02},
        acct={"equity": 99.0, "balance": 100.0})
    assert _by(snap)["risk halt"].status == PASS
    out = render_preflight([Check(
        "risk halt", PASS,
        "not halted, loss streak 1, drawdown 9.90% of the "
        "15% limit, peak drawdown 20.10% recovered")])
    assert out.startswith("🟢"), out


@pytest.mark.parametrize("detail", [
    "engine sidelined", "shutdown", "detlah",
    "trading barred", "entries forbidden", "quarantined",
    "current drawdown 20.10%", "drawdown 15.00%",
    "6 consecutive losses", "loss streak 6",
    _b64(_b64("halted")),
])
def test_synonym_halt_detail_never_renders_green(detail):
    out = render_preflight([Check("risk halt", PASS, detail)])
    assert not out.startswith("🟢"), out


# ------------------------------------------------ composed rehearsals
def test_latched_201_peak_equity_in_profit_renders_exact():
    snap = _risk({
        "halted": True, "halt_reason": "drawdown",
        "halt_causes": ["drawdown"],
        "day_start_balance": 100.0, "equity": 120.0,
        "balance": 120.0, "max_drawdown_pct": 0.15,
        "peak_drawdown_pct": 0.201},
        acct={"equity": 120.0, "balance": 120.0})
    row = _by(snap)["risk halt"]
    assert row.status == FAIL
    assert "HALT LATCHED" in row.detail
    assert "equity 120.00" in row.detail
    assert "day start 100.00" in row.detail
    assert "peak drawdown 20.10%" in row.detail
    assert "below 10%" in row.detail
    assert "limit 15%" in row.detail


def test_recovery_below_10_renders_clear_at_10_still_latched():
    base = {"day_start_balance": 100.0, "balance": 100.0,
            "max_drawdown_pct": 0.15,
            "peak_drawdown_pct": 0.201}
    snap = _risk({**base, "equity": 90.1},
                 acct={"equity": 90.1, "balance": 100.0})
    row = _by(snap)["risk halt"]
    assert row.status == PASS, row
    assert "drawdown 9.90%" in row.detail
    snap = _risk({**base, "equity": 90.0},
                 acct={"equity": 90.0, "balance": 100.0})
    assert _by(snap)["risk halt"].status == FAIL


def test_decimal_fraction_hair_at_halt_and_clear_lines():
    base = {"day_start_balance": Decimal(100),
            "balance": Decimal(100),
            "max_drawdown_pct": Decimal("0.15"),
            "peak_drawdown_pct": Decimal("0.201")}
    # A hair under the 10% clear line: recovered, renders clear.
    snap = _risk({**base, "equity": Decimal("90.000000000000001")},
                 acct={"equity": 90.0, "balance": 100.0})
    assert _by(snap)["risk halt"].status == PASS
    # A hair over it: the latch should still be holding.
    snap = _risk({**base, "equity": Decimal("89.999999999999999")},
                 acct={"equity": 90.0, "balance": 100.0})
    assert _by(snap)["risk halt"].status == FAIL
    # Decimal/Fraction equity past the 15% halt, no latch: FAIL
    # with the exact guard numbers, never a corrupt-read WARN.
    for equity in (Decimal("79.9"), Fraction(799, 10)):
        snap = _risk({
            "day_start_balance": 100.0, "equity": equity,
            "balance": 100.0, "max_drawdown_pct": 0.15,
            "peak_drawdown_pct": 0.201},
            acct={"equity": 79.9, "balance": 100.0})
        row = _by(snap)["risk halt"]
        assert row.status == FAIL, row
        assert "20.10%" in row.detail and "15%" in row.detail


def test_corrupt_halt_state_renders_human_reset():
    row = _by(_risk({"halted": "yes"}))["risk halt"]
    assert row.status in (WARN, FAIL)
    assert "manual reset" in row.detail, row.detail


def test_foreign_scale_anchor_and_balance_never_pass():
    snap = _risk({"day_start_balance": 21.0, "equity": 100.0,
                  "balance": 100.0, "max_drawdown_pct": 0.15,
                  "peak_drawdown_pct": 0.0},
                 acct={"equity": 100.0, "balance": 100.0})
    assert _by(snap)["risk halt"].status == WARN
    snap = _risk({"day_start_balance": 100.0, "equity": 100.0,
                  "balance": 10000.0, "max_drawdown_pct": 0.15,
                  "peak_drawdown_pct": 0.0},
                 acct={"equity": 100.0, "balance": 10000.0})
    assert _by(snap)["risk halt"].status == WARN


# ------------------------------------------------ mirror-as-owner synonyms
@pytest.mark.parametrize("extra", [
    {"boss_id": MIRROR}, {"master_id": MIRROR},
    {"superadmin_id": MIRROR}, {"root_id": MIRROR},
    {"proprietor_id": MIRROR}, {"primary_user_id": MIRROR},
    {"commander_id": MIRROR}, {"chief_id": MIRROR},
    {"principal_id": MIRROR}, {"owner_ids": [MIRROR]},
    {"owners": [MIRROR]}, {"admins": [MIRROR]},
    {"chat_ids": [MIRROR]}, {"telegram_ids": [MIRROR]},
    {"owner_id": _b64(_b64(MIRROR))},
    {"owner_id": MIRROR[::-1]},
    {"owner_id": Fraction(int(MIRROR), 1)},
    {"owner_id": type("I", (int,), {})(int(MIRROR))},
    {"telegram": deque([{"owner_id": MIRROR}])},
    {"telegram": MappingProxyType({"owner_id": MIRROR})},
])
def test_mirror_as_owner_synonyms_never_pass(extra):
    snap = _healthy()
    snap.update(extra)
    assert _by(snap)["mirror scoping"].status == FAIL


def test_honest_owner_still_passes():
    snap = _healthy()
    snap["owner_id"] = "123456789"
    assert _by(snap)["mirror scoping"].status == PASS


# ------------------------------------------------ secret dress
@pytest.mark.parametrize("reason", [
    f"tokens={SECRET}", f"tokens {SECRET}",
    f"token: is {SECRET}", f"credentials are {SECRET}",
    f"password equals {SECRET}", f"passphrase={SECRET}",
    f"passcode={SECRET}", f"access_key={SECRET}",
    f"nekot={SECRET}", f"token was {SECRET}",
    f"token: the value is {SECRET}",
    f"seed phrase {SECRET}", f"mnemonic {SECRET}",
    f"secret key {SECRET}",
])
def test_secret_synonym_dress_never_renders(reason):
    snap = _risk({"halted": True, "halt_reason": reason})
    out = render_preflight(run_preflight(snap))
    assert SECRET not in out, out
    assert SECRET not in reporting._redact_secrets(reason)


# ------------------------------------------------ reporting synonyms
def _trade(i, r, **extra):
    row = {"playbook": "pb", "direction": 1, "r_net": r,
           "pnl_money": float(r) * 10,
           "closed_ts": NOW.isoformat(),
           "opened_ts": NOW.isoformat(), "reason": "tp",
           "alert_id": str(i), "ticket": i, "entry": 100.0,
           "exit": 100.0 + float(r), "symbol": "XAUUSD"}
    row.update(extra)
    return row


@pytest.mark.parametrize("loss", [
    _trade(2, -5.0, symbol=_b64(_b64("XAUUSD"))),
    _trade(2, -5.0, symbol="DSUUAX"),
    _trade(2, Decimal(-5), pnl_money=Decimal(-50)),
    _trade(2, Fraction(-5, 1), pnl_money=Fraction(-50, 1)),
])
def test_encoded_or_exact_loss_is_counted(loss):
    stats = reporting._stats([_trade(1, 2.0), loss])
    assert stats["trades"] == 2, stats
    assert stats["total_r"] == -3.0, stats


@pytest.mark.parametrize("loss", [
    _trade(2, 2.0, sidelined=True),
    _trade(2, 2.0, shutdown=True),
    _trade(2, 2.0, barred=True),
    _trade(2, 2.0, status="sidelined"),
    _trade(2, 2.0, outcome="defeat"),
    _trade(2, 2.0, outcome="wiped_out"),
    _trade(2, 2.0, outcome="negative"),
    _trade(2, 2.0, status="running"),
    _trade(2, 2.0, status="ongoing"),
    _trade(2, 2.0, status="unfilled"),
    _trade(2, 2.0, status="resting"),
    _trade(2, 2.0, flag_for_review=True),
    _trade(2, 2.0, review_pending=True),
    _trade(2, 2.0, disputed=True),
    _trade(2, 2.0, unreconciled=True),
    _trade(2, 2.0, detail=deque([{"halted": True}])),
    _trade(2, 2.0, detail=MappingProxyType({"halted": True})),
    _trade(2, 2.0, detail=type("L", (list,), {})(
        [{"halted": True}])),
    _trade(2, 2.0, status=b"halted"),
    _trade(2, 2.0, detail=b'{"r_net": -5}'),
])
def test_synonym_row_never_grades_clean(loss):
    stats = reporting._stats([_trade(1, 2.0), loss])
    clean = (stats["trades"] == 2 and stats["win_rate"] == 100.0
             and not stats.get("needs_review"))
    assert not clean, stats


# ------------------------------------------------ monitor coherence
def test_monitor_incoherent_live_never_nominal(tmp_path):
    m = DivergenceMonitor(state_dir=str(tmp_path))
    for live in (
            LiveStats(trades=20, wins=20, total_r=-40.0,
                      zones_touched=20, zones_respected=17),
            LiveStats(trades=20, wins=20, total_r=40.0,
                      zones_touched=20, zones_respected=17,
                      recent_rs=[-2.0] * 20),
            LiveStats(trades=20, wins=8, total_r=0.0,
                      gross_win_r=-5.0, gross_loss_r=5.0,
                      zones_touched=20, zones_respected=17)):
        assert m.check(live)[0] == Status.HALT, live


def test_monitor_decimal_evidence_is_judged(tmp_path):
    m = DivergenceMonitor(state_dir=str(tmp_path))
    live = LiveStats(trades=20, wins=8,
                     total_r=Decimal(-40),
                     zones_touched=20, zones_respected=17)
    assert m.check(live)[0] != Status.NOMINAL
    result = m.check_segmented(
        MetricResult(Decimal("0.0"), 20, 20),
        Fraction(2, 5), "seg")
    assert result is not None and result.worse


def test_snapshot_records_and_counts_coherence():
    snap = {"schema_v": 1, "journal_seq": 2, "trades": 2,
            "wins": 2, "total_r": 4.0, "gross_win_r": 4.0,
            "gross_loss_r": 0.0, "recent_rs": [2.0, 2.0],
            "recent_records": [], "field_counts": {}}
    assert _snapshot_usable(snap, 2) is True
    bad = dict(snap, recent_records=[{"r_multiple": -5.0},
                                     {"r_multiple": -5.0}])
    assert _snapshot_usable(bad, 2) is False
    bad = dict(snap, field_counts={"r_multiple": 999})
    assert _snapshot_usable(bad, 2) is False
    bad = dict(snap, total_execution_cost_r=999.0,
               trades_with_exec_data=2)
    assert _snapshot_usable(bad, 2) is False


def test_manual_clear_secret_synonym_never_leaks(tmp_path):
    ctl = RecoveryController(
        DivergenceMonitor(state_dir=str(tmp_path)))
    _status, reason = ctl.manual_clear(f"passphrase={SECRET}")
    assert SECRET not in reason


# ------------------------------------------------ risk_reset evidence
def _state(tmp_path, extra):
    state = {
        "day": NOW.date().isoformat(),
        "day_start_balance": 100.0, "day_realized": 0.0,
        "day_pnl_unknown": 0,
        "week": NOW.strftime("%G-W%V"),
        "week_start_balance": None, "week_realized": 0.0,
        "week_pnl_unknown": 0, "peak_balance": None,
        "consecutive_losses": 0, "halted": False,
        "halt_reason": "", "halt_causes": [],
        "peak_drawdown_pct": 0.0, "last_equity": 100.0,
        "halt_cleared_note": "", "anchor_corrected_note": "",
        "trades_today": 0}
    state.update(extra)
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state))
    return path


@pytest.mark.parametrize("extra", [
    {"sidelined": True}, {"shutdown": True},
    {"needs_review": True}, {"status": "sidelined"},
    {"last_equity": 79.9, "peak_drawdown_pct": 0.201},
    {"consecutive_losses": 6},
])
def test_risk_reset_never_calls_halt_evidence_nothing(
        tmp_path, capsys, extra):
    state = _state(tmp_path, extra)
    before = state.read_text()
    rc = risk_reset.main([
        "--reason", "operator reviewed", "--state", str(state),
        "--journal", str(tmp_path / "j.jsonl")])
    out = capsys.readouterr().out
    assert rc == 2, out
    assert "nothing to reset" not in out
    assert state.read_text() == before


def test_risk_reset_honest_and_latched_still_work(tmp_path):
    state = _state(tmp_path, {})
    rc = risk_reset.main([
        "--reason", "operator reviewed", "--state", str(state),
        "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 0
    state = _state(tmp_path, {
        "halted": True, "halt_reason": "drawdown 20.1%",
        "halt_causes": ["drawdown"],
        "peak_drawdown_pct": 0.201, "last_equity": 120.0})
    rc = risk_reset.main([
        "--reason", "operator reviewed", "--state", str(state),
        "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 0
    assert json.loads(state.read_text())["halted"] is False


def test_risk_reset_reversed_secret_reason_refused(tmp_path):
    state = _state(tmp_path, {
        "halted": True, "halt_reason": "drawdown",
        "halt_causes": ["drawdown"]})
    rc = risk_reset.main([
        "--reason", f"nekot {SECRET}", "--state", str(state),
        "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 2
    assert json.loads(state.read_text())["halted"] is True
