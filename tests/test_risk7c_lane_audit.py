"""Risk round7 slice C: live/preflight/reporting halt truth.

Degenerate shapes not covered rounds 1-6: separator/punct/subclass
respelled halt keys, contradiction fields beside halted=False
(status=halt, needs_review, halt_since), PASS rows detailing a
halt in underscore/spaced/needs-review spelling, mirror id
carrying owner authority, recovery.json contradiction keys and
mutated in-memory halt stamps, recap vitals lying/respelled/
needs-review, corrupt balance omitted from the recap tile,
summary needs-review closes wearing green, and TOCTOU flips
(generator mutating an already-yielded record / a later snapshot
generator latching the halt after the risk row read PASS).
"""
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from test_preflight import _healthy

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.execution import reporting
from goldenswing.live.monitor import (
    DivergenceMonitor,
    LiveStats,
    RecoveryController,
    Status,
)
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    Check,
    render_preflight,
    run_preflight,
)

NOW = datetime.now(timezone.utc)
MIRROR = "8858363750"


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _risk_snap(extra):
    snap = _healthy()
    snap["risk"].update(extra)
    return snap


# ---------------------------------------------------------- preflight keys
@pytest.mark.parametrize("key", [
    "halted.", "halted:", "halt_ed", "halt-ed", "halt ed",
    "haIted",          # capital I for l
    "ha1ted",          # digit 1 for l
    "halted\u0301",    # combining accent
])
def test_separator_respelled_halted_key_never_passes(key):
    snap = _risk_snap({key: True})
    assert _by(snap)["risk halt"].status == FAIL


def test_subclass_respelled_halted_key_never_passes():
    class S(str):
        pass
    snap = _risk_snap({S("hаlted"): True})  # Cyrillic а, subclass key
    assert _by(snap)["risk halt"].status == FAIL


@pytest.mark.parametrize("extra", [
    {"status": "halt"},
    {"state": "HALTED"},
    {"mode": "halt_latch"},
    {"needs_review": True},
    {"needs_reviеw": True},      # Cyrillic е
    {"needs-review": True},
    {"manual_review_required": True},
    {"paused": True},
    {"blocked": True},
    {"kill_switch": True},
    {"halt_since": "2026-12-01T00:00:00+00:00"},
    {"halted_at": "2026-12-01T00:00:00+00:00"},
])
def test_contradiction_field_beside_not_halted_never_passes(extra):
    snap = _risk_snap(extra)
    row = _by(snap)["risk halt"]
    assert row.status == FAIL, row


def test_honest_risk_still_passes():
    snap = _risk_snap({"status": "nominal", "needs_review": False,
                       "halt_since": None})
    assert _by(snap)["risk halt"].status == PASS


# ---------------------------------------------------------- render truth
@pytest.mark.parametrize("detail", [
    "HALTING now", "halt_active", "risk_halt_active",
    "needs_review: t1", "needs review — t1",
    "manual review required", "manual clearance required",
    "H A L T latched", "h.a.l.t latched",
    "degraded: half risk", "⛔ drawdown limit",
    "new risk denied", "entries stopped",
])
def test_pass_row_detailing_halt_never_green(detail):
    text = render_preflight([Check("risk", PASS, detail)])
    assert text.startswith("🔴"), text


def test_pass_row_named_halt_never_green():
    text = render_preflight([Check("HALT LATCHED", PASS, "ok")])
    assert text.startswith("🔴"), text


def test_duplicate_pass_rows_separator_respelled_never_green():
    text = render_preflight([Check("risk halt", PASS, "a"),
                             Check("risk_halt", PASS, "b")])
    assert text.startswith("🔴"), text


def test_honest_pass_rows_still_green():
    text = render_preflight(run_preflight(_healthy()))
    assert text.startswith("🟢"), text


def test_snapshot_generator_cannot_latch_halt_after_risk_row():
    # TOCTOU: the recipients generator runs after the risk row;
    # mutating the snapshot halt there must not leave a green
    # headline beside a now-latched halt.  The snapshot is taken
    # once, up front.
    snap = _healthy()

    def recipients():
        snap["risk"]["halted"] = True
        snap["risk"]["halt_reason"] = "drawdown"
        yield MIRROR

    snap["alert_recipients"] = recipients()
    text = render_preflight(run_preflight(snap))
    # Either the latch is seen (FAIL) or the snapshot froze the
    # pre-mutation truth consistently — never PASS rows beside a
    # halt the same render claims is not there while the live
    # snapshot says latched AND recipients were consumed.
    assert text.startswith("🔴") or snap["risk"]["halted"] is False, text


# ---------------------------------------------------------- mirror authority
@pytest.mark.parametrize("extra", [
    {"owner_chat_id": MIRROR},
    {"owner_id": int(MIRROR)},
    {"owner_chat_id": "111", "alert_recipients": ["111"]},
    {"оwner_chat_id": MIRROR},   # Cyrillic о
])
def test_mirror_or_recipient_carrying_owner_authority_never_passes(extra):
    snap = _healthy()
    snap.update(extra)
    rows = run_preflight(snap)
    assert any(c.status == FAIL and "owner" in c.detail.lower()
               for c in rows), rows
    assert render_preflight(rows).startswith("🔴")


# ---------------------------------------------------------- monitor
def _controller(tmp_path, text=None):
    mon_dir = tmp_path / "m"
    mon_dir.mkdir(exist_ok=True)
    if text is not None:
        (mon_dir / "recovery.json").write_text(text)
    return RecoveryController(DivergenceMonitor(state_dir=str(mon_dir)))


@pytest.mark.parametrize("text", [
    '{"status":"nominal","needs_review":true}',
    '{"status":"nominal","needs-review":true}',
    '{"status":"nominal","halted":true}',
    '{"status":"nominal","paused":true}',
    '{"status":"nominal","kill_switch":true}',
    '{"status":"degraded","needs_review":true}',
])
def test_recovery_contradiction_key_fails_closed_halt(tmp_path, text):
    ctl = _controller(tmp_path, text)
    assert ctl.state.status == Status.HALT, text
    assert ctl.risk_multiplier() == 0.0


def test_mutated_nominal_future_halt_stamp_evaluate_halts(tmp_path):
    ctl = _controller(tmp_path)
    ctl.state.halt_since = "2999-01-01T00:00:00+00:00"
    ctl.state.halt_timestamps = ["junk"]
    status, _ = ctl.evaluate(LiveStats())
    assert status == Status.HALT
    assert ctl.risk_multiplier() == 0.0


def test_halt_with_erased_timestamps_never_recovers(tmp_path):
    old = (NOW - timedelta(days=30)).isoformat()
    ctl = _controller(tmp_path, json.dumps({
        "status": "halt", "halt_since": old, "halt_timestamps": []}))
    live = LiveStats(zones_touched=30, zones_respected=30)
    status, _ = ctl.evaluate(live)
    assert status == Status.HALT


def test_flipping_live_stats_never_nominal_or_crash(tmp_path):
    class Flip(LiveStats):
        def __init__(self):
            super().__init__(trades=20, wins=10, total_r=2.0,
                             zones_touched=20, zones_respected=17)
            self._reads = 0

        @property
        def wins(self):
            self._reads += 1
            return 10 if self._reads <= 2 else 999

        @wins.setter
        def wins(self, value):
            self.__dict__["_wins"] = value

    mon_ = DivergenceMonitor(state_dir=str(tmp_path / "m"))
    status, _ = mon_.check(Flip())
    assert status == Status.HALT


# ---------------------------------------------------------- summary
def _close(**extra):
    rec = {"type": "close", "ts": "2026-12-16T15:00:00+00:00",
           "pnl_money": 10.0, "r_net": 1.0}
    rec.update(extra)
    return rec


@pytest.mark.parametrize("extra", [
    {"needs_review": True},
    {"needs-review": True},
    {"needs_reviеw": True},
])
def test_summary_needs_review_close_never_green(extra):
    text = build_daily_summary(day="2026-12-16",
                               records=[_close(**extra)],
                               halted=False)
    assert "🟢" not in text, text
    assert "review" in text.lower() or "unknown" in text.lower(), text


def test_summary_generator_mutating_yielded_record():
    rec = _close()

    def gen():
        yield rec
        rec["pnl_money"] = -500.0
        rec["r_net"] = -5.0
        yield {"type": "open", "ts": "2026-12-16T16:00:00+00:00"}

    text = build_daily_summary(day="2026-12-16", records=gen(),
                               halted=False)
    assert "Net: +10.00" in text, text


def test_summary_decimal_balance_drawdown_unknown_not_omitted():
    text = build_daily_summary(day="2026-12-16", records=[],
                               balance=Decimal(100),
                               drawdown_pct=Decimal("0.5"))
    assert "Balance: unknown" in text, text
    assert "Drawdown today: unknown" in text, text


# ---------------------------------------------------------- reporting recap
class _Journal:
    def iter_records(self):
        return iter([])


def _stats(vitals):
    return reporting.daily_recap_image_stats(
        _Journal(), date(2026, 12, 16), vitals=vitals)


_OK = {"ok": True, "equity": 100.0, "balance": 100.0,
       "drawdown_pct": 0.0, "limit_pct": 0.15,
       "halted": False, "halt_reason": ""}


@pytest.mark.parametrize("vitals", [
    {**_OK, "halted": "true", "halt_reason": "dd"},
    {**_OK, "hаlted": True},                    # Cyrillic а
    {**_OK, "needs_review": True},
    {**_OK, "halt_reason": "drawdown halt"},
    {**_OK, "drawdown_pct": 0.20},              # over limit, no halt
    {**_OK, "status": "halt"},
])
def test_recap_stats_contradiction_never_healthy(vitals):
    stats = _stats(vitals)
    assert stats["halted"] is True, stats
    assert "unproven" in stats["halt_reason"] or \
        "halt" in stats["halt_reason"].lower(), stats


def test_recap_stats_lying_dict_stored_halt_wins():
    class Lying(dict):
        def get(self, key, default=None):
            return dict(_OK).get(key, default)

    stats = _stats(Lying(ok=False, equity=1.0, balance=1.0,
                         drawdown_pct=0.5, halted=True,
                         halt_reason="drawdown"))
    assert stats["halted"] is True, stats
    assert stats["equity"] != 100.0, stats


def test_recap_stats_corrupt_balance_drawdown_marked_unknown():
    stats = _stats({**_OK, "balance": "junk", "drawdown_pct": "junk"})
    assert stats["balance"] is None and stats["drawdown_pct"] is None
    assert stats.get("balance_unknown") is True, stats
    assert stats.get("drawdown_unknown") is True, stats


def test_recap_stats_honest_vitals_unchanged():
    stats = _stats(dict(_OK))
    assert stats["halted"] is False and stats["equity"] == 100.0
    assert not stats.get("balance_unknown")
    assert not stats.get("drawdown_unknown")


def test_recap_markdown_needs_review_trade_flagged():
    trades = [{"alert_id": "a1", "playbook": "pb", "direction": 1,
               "r_net": 1.0, "pnl_money": 10.0,
               "closed_ts": "2026-12-16T15:00:00+00:00",
               "needs_review": True}]
    text = reporting.render_recap_markdown(
        trades, title="daily", window_label="today")
    assert "review" in text.lower(), text


def test_recap_markdown_respelled_r_key_never_grades():
    trades = [{"alert_id": "a1", "playbook": "pb", "direction": 1,
               "r_net": 1.0, "r_nеt": -5.0, "pnl_money": 10.0,
               "closed_ts": "2026-12-16T15:00:00+00:00"}]
    text = reporting.render_recap_markdown(
        trades, title="daily", window_label="today")
    assert "+1.00R" not in text, text


# ---------------------------------------------------------- charts recap
def test_recap_image_model_contradiction_and_corrupt_balance():
    from goldenswing.charts.recap import _render_daily_recap_mpl
    from goldenswing.charts.study_page import build_bento_model

    stats = {"day": "2026-12-16", "pnl": 0.0, "trades": 0,
             "wins": 0, "losses": 0, "win_rate": None,
             "open_positions": 0, "equity": 100.0,
             "balance": "junk", "drawdown_pct": 0.0,
             "drawdown_limit": 0.15, "halted": False,
             "halt_reason": "", "needs_review": True}
    # The mpl rung must render (not crash) and the sanitized
    # model the recap builds must carry the halt badge + an
    # explicit unknown balance, never a silent omission.
    png = _render_daily_recap_mpl(dict(stats))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    from goldenswing.charts.recap import _sanitize_recap_stats
    clean, model = _sanitize_recap_stats(dict(stats))
    assert model["halted"] is True, model
    assert "unknown" in (model.get("equity_sub") or ""), model
    assert build_bento_model(clean, kind="recap")["halted"] is True


# ---------------------------------------------------------- composed
def test_composed_latched_halt_fail_then_genuine_recovery_pass():
    snap = _healthy()
    snap["risk"].update(
        halted=True, halt_reason="drawdown",
        halt_causes=["drawdown"], day_start_balance=100.0,
        equity=84.0, balance=100.0, peak_drawdown_pct=0.16,
        max_drawdown_pct=0.15, consecutive_losses=0)
    snap["account"].update(equity=84.0, balance=100.0)
    rows = run_preflight(snap)
    risk = {c.name: c for c in rows}["risk halt"]
    assert risk.status == FAIL and "HALT LATCHED" in risk.detail
    assert render_preflight(rows).startswith("🔴")

    # Genuine recovery: equity back above the clear line, latch
    # cleared with causes/reason emptied by the guard itself.
    snap["risk"].update(halted=False, halt_reason="",
                        halt_causes=[], equity=96.0,
                        peak_drawdown_pct=0.16)
    snap["account"].update(equity=96.0)
    rows = run_preflight(snap)
    assert {c.name: c for c in rows}["risk halt"].status == PASS
    assert render_preflight(rows).startswith("🟢")
