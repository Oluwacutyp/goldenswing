"""Risk round12 slice C: preflight/monitor/reporting/reset.

Beyond round11 (synonym/double-encoded halt vocabulary):
plain-English dissent sentences ("account blown", "drawdown
breached", "six losses in a row") under summary/report/verdict
keys, set/frozenset scalar evidence, affix keys (account_blown,
panic_stop, no_more_trades), percent-word/fraction dress in
rendered PASS details, mirror respelled as approver/authority/
callback-owner, callback/button reset vocabularies in reports,
generator/set detail rows, corrupt economics twins (wrapper /
huge-int r_net), plain-phrase secrets (recovery phrase, iban,
cvv, otp, backup codes), monitor set/generator recent_rs
dropped into NOMINAL, summary open_positions past the
max_positions=3 cap reading clean, and risk_reset clearing a
latched halt on a mirror/callback/auto authority claim.
Honest vocabulary (token_count, pin_bar, session_open,
fencing_token, sweep_index, planned_targets, margin_*,
currency_*) is pinned beside every expansion.
"""
import json
from datetime import datetime, timezone

import pytest
import risk_reset
from test_preflight import _healthy

from goldenswing.alerts import summary
from goldenswing.execution import reporting
from goldenswing.live.monitor import (
    DivergenceMonitor,
    LiveStats,
    RecoveryController,
    Status,
    _snapshot_usable,
)
from goldenswing.live.preflight import (
    FAIL,
    PASS,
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


# --------------------------------------- plain-English dissent
@pytest.mark.parametrize("extra", [
    {"note": "account blown"},
    {"detail": "trading has stopped"},
    {"status": "drawdown breached"},
    {"status": "account blown"},
    {"reason": "loss limit hit"},
    {"message": "max drawdown exceeded"},
    {"summary": "halted"},
    {"summary": "we are halted now"},
    {"report": "drawdown breached"},
    {"verdict": "account blown"},
    {"health": "halted"},
    {"headline": "equity wiped out"},
    {"text": "six losses in a row"},
    {"alert": "6 losses straight"},
    {"warning": "halted"},
    {"memo": "drawdown breached"},
    {"diagnosis": "account blown"},
    {"state": "loss limit hit"},
    {"account_blown": True},
    {"blown_account": True},
    {"loss_limits_hit": True},
    {"no_more_trades": True},
    {"panic_stop": True},
    {"hard_stop_hit": True},
    {"dd_limit_hit": True},
    {"max_dd_hit": True},
    {"detail": {"halted"}},
    {"detail": frozenset({"halted"})},
    {"detail": {"account blown"}},
    {"tags": {"drawdown breached"}},
])
def test_plain_english_dissent_never_passes(extra):
    row = _by(_risk(extra))["risk halt"]
    assert row.status == FAIL, row


def test_honest_vocabulary_still_passes():
    snap = _risk({
        "stop_loss": 2.6, "take_profit": 5.0,
        "token_count": 5, "pin_bar": True,
        "session_open": "09:00", "fencing_token": 7,
        "sweep_index": 2, "planned_targets": [2030.0],
        "margin_level": 200.0, "currency_pair": "XAUUSD",
        "halt_cleared_note": "cleared on recovery",
        "open_positions": 3, "consecutive_losses": 1})
    assert _by(snap)["risk halt"].status == PASS
    for text in ("token_count 5", "pin_bar 3",
                 "session_open 09:00", "fencing_token 7",
                 "sweep_index 2", "planned_targets 3",
                 "margin_level 200", "currency_pair XAUUSD"):
        assert text in render_preflight(
            [Check("risk halt", PASS, text)]), text
        assert reporting._redact_secrets(text) == text
        assert summary._redact_secrets(text) == text


@pytest.mark.parametrize("detail", [
    "account blown",
    "drawdown is 20.1 percent",
    "drawdown: twenty percent",
    "drawdown 0.201",
    "drawdown fraction 0.201",
    "peak drawdown 20.10% current",
    "losses: 6 in a row",
    "six consecutive losses",
    "loss limit hit",
    "equity wiped out",
])
def test_breached_dress_never_renders_green(detail):
    out = render_preflight([Check("risk halt", PASS, detail)])
    assert not out.startswith("🟢"), out


def test_honest_peak_history_still_renders_green():
    out = render_preflight([Check(
        "risk halt", PASS,
        "not halted, loss streak 1, drawdown 9.90% of the "
        "15% limit, peak drawdown 20.10% recovered")])
    assert out.startswith("🟢"), out


# --------------------------------------- mirror-as-authority
@pytest.mark.parametrize("extra", [
    {"authorized_user": MIRROR},
    {"approver_id": MIRROR},
    {"reset_authority": MIRROR},
    {"callback_owner": MIRROR},
    {"button_owner": MIRROR},
    {"report_owner_id": MIRROR},
    {"authority_id": MIRROR},
    {"approval_chat_id": MIRROR},
])
def test_mirror_as_authority_never_passes(extra):
    snap = _healthy()
    snap.update(extra)
    assert _by(snap)["mirror scoping"].status == FAIL


# --------------------------------------- plain-phrase secrets
@pytest.mark.parametrize("reason", [
    f"recovery phrase {SECRET}",
    f"recovery phrases {SECRET}",
    f"iban {SECRET}",
    f"IBAN: {SECRET}",
    f"cvv {SECRET}",
    f"CVV2 {SECRET}",
    f"otp {SECRET}",
    f"one-time code {SECRET}",
    f"backup codes {SECRET}",
    f"authenticator code {SECRET}",
    f"pin code {SECRET}",
    f"sort code {SECRET}",
    f"account number {SECRET}",
    f"routing number {SECRET}",
    f"private phrase {SECRET}",
])
def test_plain_phrase_secret_never_renders(reason):
    snap = _risk({"halted": True, "halt_reason": reason})
    assert SECRET not in render_preflight(run_preflight(snap))
    assert SECRET not in reporting._redact_secrets(reason)
    assert SECRET not in summary._redact_secrets(reason)


# --------------------------------------- reporting rows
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
    _trade(2, 2.0, note="actually a loss, account blown"),
    _trade(2, 2.0, outcome="blown"),
    _trade(2, 2.0, detail=(x for x in [{"halted": True}])),
    _trade(2, 2.0, detail={"halted"}),
    _trade(2, 2.0, r_net={"value": -5.0}),
    _trade(2, 2.0, r_net=10 ** 400),
    _trade(2, 2.0, pnl_money=10 ** 400),
    _trade(2, 2.0, owner_id=MIRROR),
    _trade(2, 2.0, approver_id=MIRROR),
    _trade(2, 2.0, callback_data="risk_reset:approve"),
    _trade(2, 2.0, buttons=[{"text": "Reset halt",
                             "callback_data": "reset_halt"}]),
    _trade(2, 2.0, note="drawdown 20.10% safe"),
    _trade(2, 2.0, reason="stop loss hit, lost money"),
    _trade(2, 2.0, losses=6),
    _trade(2, 2.0, account_blown=True),
])
def test_phrase_or_authority_row_never_grades_clean(loss):
    stats = reporting._stats([_trade(1, 2.0), loss])
    clean = (stats["trades"] == 2
             and stats["win_rate"] == 100.0
             and not stats.get("needs_review")
             and not stats.get("r_unknown"))
    assert not clean, stats


# --------------------------------------- summary surfaces
def _close(i, pnl=20.0, **extra):
    row = {"type": "close", "ts": NOW.isoformat(),
           "alert_id": str(i), "ticket": i,
           "pnl_money": pnl, "r_net": pnl / 10.0}
    row.update(extra)
    return row


def test_summary_open_positions_past_cap_never_clean():
    out = summary.build_daily_summary(
        day=NOW.date().isoformat(),
        records=[_close(1)], open_positions=4)
    assert "max_positions 3" in out, out
    assert "🟢" not in out, out


@pytest.mark.parametrize("extra", [
    {"note": "account blown"},
    {"detail": {"halted"}},
    {"owner_id": MIRROR},
    {"callback_data": "reset_halt"},
    {"outcome": "blown"},
])
def test_summary_dissent_record_never_clean(extra):
    out = summary.build_daily_summary(
        day=NOW.date().isoformat(),
        records=[_close(1), _close(2, **extra)])
    assert "🟢" not in out, out
    assert "Win rate today: 100%" not in out, out


def test_summary_honest_day_still_green():
    out = summary.build_daily_summary(
        day=NOW.date().isoformat(),
        records=[_close(1)], open_positions=3)
    assert "🟢" in out, out


# --------------------------------------- monitor coherence
def test_monitor_set_or_generator_recent_never_nominal(tmp_path):
    m = DivergenceMonitor(state_dir=str(tmp_path))
    base = {"trades": 20, "wins": 8, "total_r": 2.0,
            "gross_win_r": 10.0, "gross_loss_r": -8.0,
            "zones_touched": 20, "zones_respected": 17}
    for recent in ({-2.0, 0.1},
                   (x for x in [-2.0] * 20),
                   frozenset({-2.0})):
        live = LiveStats(**base, recent_rs=recent)
        assert m.check(live)[0] == Status.HALT, recent
    live = LiveStats(**{**base, "wins": 20,
                        "recent_rs": [0.1] * 20})
    assert m.check(live)[0] == Status.HALT  # gross loss, all wins


def test_snapshot_phrase_or_authority_record_unusable():
    snap = {"schema_v": 1, "journal_seq": 2, "trades": 2,
            "wins": 2, "total_r": 4.0, "gross_win_r": 4.0,
            "gross_loss_r": 0.0, "recent_rs": [2.0, 2.0],
            "recent_records": [], "field_counts": {}}
    assert _snapshot_usable(snap, 2) is True
    for extra in ({"note": "account blown"},
                  {"owner_id": MIRROR},
                  {"callback_data": "reset_halt"}):
        bad = dict(snap, recent_records=[
            {"r_multiple": 2.0, **extra}] * 2)
        assert _snapshot_usable(bad, 2) is False, extra
    assert _snapshot_usable(
        dict(snap, trades_with_exec_data=-1), 2) is False


def test_manual_clear_plain_phrase_secret_never_leaks(tmp_path):
    ctl = RecoveryController(
        DivergenceMonitor(state_dir=str(tmp_path)))
    for note in (f"recovery phrase {SECRET}",
                 f"otp {SECRET}", f"iban {SECRET}"):
        _status, reason = ctl.manual_clear(note)
        assert SECRET not in reason


# --------------------------------------- risk_reset authority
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


_HALTED = {"halted": True, "halt_reason": "drawdown 20.1%",
           "halt_causes": ["drawdown"],
           "peak_drawdown_pct": 0.201, "last_equity": 120.0}


@pytest.mark.parametrize("reason", [
    f"mirror {MIRROR} approved",
    f"{MIRROR} approved this",
    "callback approved",
    "button pressed to reset",
    "auto reset",
    "system reset",
    f"iban {SECRET}",
    f"cvv {SECRET}",
])
def test_risk_reset_nonhuman_authority_never_clears(
        tmp_path, reason):
    state = _state(tmp_path, {**_HALTED})
    rc = risk_reset.main([
        "--reason", reason, "--state", str(state),
        "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 2
    assert json.loads(state.read_text())["halted"] is True


@pytest.mark.parametrize("extra", [
    {"note": "account blown"},
    {"status": "drawdown breached"},
    {"summary": "halted"},
    {"owner_id": MIRROR},
    {"approver_id": MIRROR},
    {"callback_data": "risk_reset:approve"},
    {"account_blown": True},
    {"panic_stop": True},
    {"note": "six consecutive losses"},
])
def test_risk_reset_never_calls_dissent_nothing(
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


def test_risk_reset_honest_human_still_clears(tmp_path):
    state = _state(tmp_path, {**_HALTED})
    rc = risk_reset.main([
        "--reason", "operator reviewed the drawdown halt",
        "--state", str(state),
        "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 0
    assert json.loads(state.read_text())["halted"] is False
