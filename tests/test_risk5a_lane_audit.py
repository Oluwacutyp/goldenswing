"""Risk degenerate round 5a audit (failing-first).

Headline: a latched drawdown halt whose day anchor was missing /
corrupt in the state file cleared ITSELF on the first balance or
equity read — the read anchored the day at the depressed value,
drawdown read 0%, and the recovery-clear fired, allowing new risk
inside a -20% day.  Plus: the ``state`` view aliased the live
halt_causes list (external mutation persisted, and a cleared list
read as a legacy peak-era halt at next restart), a lying
``__int__`` count bypassed max_positions / require_stops, a
future-dated state file's anchor governed (and masked) today, a
config whose sanitized() flips between legs combined the weakest
of each leg in one check, a failed state save crashed the order
path instead of refusing, and note_equity observed a breached
equity without latching (startup status reported unhalted).
"""
import json
from datetime import date

from goldenswing.execution.risk import RiskConfig, RiskGuards

TODAY = date(2026, 12, 16)


def _g(tmp_path, raw=None, cfg=None, today=TODAY):
    path = tmp_path / "risk.json"
    if raw is not None:
        path.write_text(json.dumps(raw))
    return RiskGuards(path, cfg, today_fn=lambda: today)


def _halted_raw(**over):
    raw = {"day": "2026-12-16", "day_start_balance": 10_000.0,
           "day_realized": -2_000.0, "trades_today": 3,
           "week": "2026-W51", "week_start_balance": 10_000.0,
           "halted": True, "halt_reason": "daily drawdown hit",
           "halt_causes": ["drawdown"], "peak_drawdown_pct": 0.2,
           "last_equity": 8_000.0, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _check(g, balance=8_000.0, equity=8_000.0, **kw):
    kw.setdefault("open_risk_money", 0.0)
    kw.setdefault("new_risk_money", 10.0)
    kw.setdefault("open_count", 0)
    return g.check_new_trade(balance=balance, equity=equity, **kw)


# ------------------------------------------- anchorless latched halt
def test_anchorless_drawdown_halt_never_self_clears(tmp_path):
    for over in ({"day_start_balance": None},
                 {"day_start_balance": "x"},
                 {"day_start_balance": 0},
                 {"day": "garbage"},
                 {"day": "2026-12-16T10:00:00"}):
        g = _g(tmp_path, _halted_raw(**over))
        assert g.halted
        dec = _check(g)
        assert not dec.allowed and g.halted, over
        # Even a genuine-looking recovery read cannot clear a halt
        # whose anchor is unknown: human reset only.
        assert g.note_equity(20_000.0, balance=20_000.0) is False
        assert g.halted, over
        assert "state_corrupt" in g.state["halt_causes"], over


def test_anchorless_halt_survives_restart_and_human_reset_works(
        tmp_path):
    g = _g(tmp_path, _halted_raw(day_start_balance=None))
    _check(g)
    g2 = _g(tmp_path)  # restart on the persisted file
    assert g2.halted and not _check(g2).allowed
    g2.reset_halt()
    assert not g2.halted
    assert _check(g2, balance=8_000.0).allowed


def test_yesterdays_anchorless_halt_still_rolls_clear(tmp_path):
    # Owner ruling: yesterday's drawdown halt never halts today,
    # anchor or no anchor — the corrupt-cause guard must not
    # resurrect it across a genuine day roll.
    g = _g(tmp_path, _halted_raw(day="2026-12-15",
                                 day_start_balance=None))
    assert not g.halted
    assert _check(g, balance=8_000.0).allowed


# ------------------------------------------------------- aliasing
def test_state_view_does_not_alias_halt_causes(tmp_path):
    g = _g(tmp_path, _halted_raw())
    view = g.state
    view["halt_causes"].clear()
    view["halt_causes"].append("state_corrupt")
    assert g.state["halt_causes"] == ["drawdown"]
    # The persisted file must not carry the external mutation
    # either (an emptied list read as a legacy halt at restart
    # and voided the latch).
    g.note_balance(8_000.0)
    g2 = _g(tmp_path)
    assert g2.halted and g2.state["halt_causes"] == ["drawdown"]


# ---------------------------------------------------- lying counts
class _AltInt(int):
    """Stored 0; __int__ answers 0 once, then -100."""

    def __new__(cls):
        return super().__new__(cls, 0)

    def __init__(self):
        self.n = 0

    def __int__(self):
        self.n += 1
        return 0 if self.n == 1 else -100


class _AltFloatCount(float):
    def __new__(cls):
        return super().__new__(cls, 0.0)

    def __init__(self):
        self.n = 0

    def __int__(self):
        self.n += 1
        return 0 if self.n == 1 else -100


def test_lying_count_never_bypasses_caps(tmp_path):
    for bad in (_AltInt(), _AltFloatCount()):
        g = _g(tmp_path)
        g.note_balance(10_000.0)
        # A negative count read past max_positions=3 and the
        # unstopped refusal; the stored value is 0, so with the
        # book otherwise clean the honest verdict is allowed —
        # but never via a negative count.  Probe the cap leg by
        # pairing it with a full book through unstopped instead:
        dec = _check(g, balance=10_000.0, equity=10_000.0,
                     open_count=bad, unstopped_positions=1)
        assert not dec.allowed  # unstopped leg still binds
        dec = _check(g, balance=10_000.0, equity=10_000.0,
                     unstopped_positions=bad.__class__())
        # stored 0 unstopped: allowed is honest; a -100 read
        # would also allow, so assert the count itself via a
        # config whose cap the negative would slip under.
        assert dec.allowed
    # Direct: the count conversion itself never yields negative.
    from goldenswing.execution.risk import _count_value
    assert _count_value(_AltInt()) == 0
    assert _count_value(_AltFloatCount()) == 0


def test_huge_counts_clamped_not_bloating(tmp_path):
    g = _g(tmp_path, {"day": "2026-12-16",
                      "day_start_balance": 10_000.0,
                      "consecutive_losses": 1e308,
                      "trades_today": 1e308})
    assert g.state["consecutive_losses"] <= 10 ** 9
    dec = _check(g, balance=10_000.0, equity=10_000.0)
    assert not dec.allowed and len(dec.reason) < 500
    assert g.halted  # clamped streak still latches fail-closed


# ---------------------------------------------- future-dated state
def test_future_dated_anchor_does_not_govern_today(tmp_path):
    g = _g(tmp_path, _halted_raw(
        day="2026-12-20", day_start_balance=100.0, halted=False,
        halt_causes=[], halt_reason="", trades_today=0,
        day_realized=0.0))
    assert g.state["day"] == "2026-12-16"
    assert g.state["day_start_balance"] is None
    # First read anchors today; a -20% slide from it then halts.
    assert _check(g, balance=10_000.0, equity=10_000.0).allowed
    assert not _check(g).allowed and g.halted


def test_future_dated_halt_kept_and_never_recovery_cleared(tmp_path):
    g = _g(tmp_path, _halted_raw(day="2026-12-20",
                                 day_start_balance=100.0))
    assert g.halted
    # Equity far above the bogus future anchor must not read as
    # a recovery and clear the latch.
    assert not _check(g).allowed and g.halted


def test_future_week_facts_reset(tmp_path):
    g = _g(tmp_path, {"day": "2026-12-16",
                      "day_start_balance": 10_000.0,
                      "week": "2026-W99", "week_start_balance": 5.0,
                      "week_realized": 123.0})
    assert g.state["week"] != "2026-W99"
    assert g.state["week_start_balance"] is None
    assert g.state["week_realized"] == 0.0


# ------------------------------------------------- config snapshot
def test_config_flip_between_legs_cannot_combine_weakest(tmp_path):
    class FlipCfg(RiskConfig):
        def __init__(self):
            super().__init__()
            self.n = 0

        def sanitized(self):
            self.n += 1
            if self.n == 1:
                return RiskConfig(max_drawdown_pct=0.99)
            return RiskConfig(max_positions=100,
                              max_consecutive_losses=100)

    g = _g(tmp_path, cfg=FlipCfg())
    g.note_balance(10_000.0)
    dec = _check(g, open_count=50)
    # One snapshot governs the whole check: either the 0.99
    # drawdown config (cap 3 refuses 50 open) or the wide-cap
    # config (15% drawdown latches at -20%) — never both weak.
    assert not dec.allowed


# ----------------------------------------------------- save failure
def test_save_failure_refuses_never_crashes(tmp_path):
    g = _g(tmp_path)
    g.note_balance(10_000.0)
    path = tmp_path / "risk.json"
    path.unlink()
    path.mkdir()  # scratch-only: every save now fails
    dec = _check(g)  # breached equity: must refuse, not raise
    assert not dec.allowed
    assert g.halted  # latch held in memory
    assert g.save_error
    # Outcome booking also survives a dead disk in memory.
    g.record_outcome(-10.0, 8_000.0)
    assert g.state["consecutive_losses"] == 1
    # A clean-looking check still refuses while persistence is
    # broken: an unpersisted anchor/halt is not a guard.
    dec = _check(g, balance=10_000.0, equity=10_000.0)
    assert not dec.allowed


def test_save_failure_recovers_when_disk_returns(tmp_path):
    g = _g(tmp_path)
    g.note_balance(10_000.0)
    path = tmp_path / "risk.json"
    path.unlink()
    path.mkdir()
    assert not _check(g, balance=10_000.0,
                      equity=10_000.0).allowed
    path.rmdir()
    assert _check(g, balance=10_000.0, equity=10_000.0).allowed
    assert g.save_error is None


# ------------------------------------------------ note_equity latch
def test_note_equity_breach_latches(tmp_path):
    g = _g(tmp_path)
    g.note_balance(10_000.0)
    assert g.note_equity(8_000.0, balance=10_000.0) is False
    assert g.halted
    assert g.state["halt_causes"] == ["drawdown"]
    # And recovery through the same seam still clears below 10%.
    assert g.note_equity(9_500.0, balance=10_000.0) is True
    assert not g.halted


# -------------------------------------------------- composed live
def test_owner_payload_halt_then_recovery_qualified(tmp_path):
    # Owner live 2026-12-14 shape: day start 30.92, equity
    # latched at -20.1%, manual trade in profit lifts equity to
    # 56.14 while balance is 24.70; a qualified candidate must
    # then pass, and only once drawdown is below the 10% clear.
    g = _g(tmp_path)
    g.note_balance(30.92)
    assert not _check(g, balance=30.92, equity=24.70,
                      new_risk_money=0.30, open_count=1).allowed
    assert g.halted
    # Still inside the hysteresis band (dd ~12%): refused.
    assert not _check(g, balance=24.70, equity=27.20,
                      new_risk_money=0.30, open_count=1).allowed
    dec = _check(g, balance=24.70, equity=56.14,
                 new_risk_money=0.30, open_count=1)
    assert dec.allowed and not g.halted
    assert "cleared on recovery" in g.state["halt_cleared_note"]
    # max_positions=3 still binds the recovered book.
    assert not _check(g, balance=24.70, equity=56.14,
                      new_risk_money=0.30, open_count=3).allowed
    # Six consecutive losses latch and survive a drawdown
    # recovery read; human reset restarts the streak.
    for _ in range(6):
        g.record_outcome(-0.10, 24.70, equity=56.14)
    assert g.halted
    assert g.state["halt_causes"] == ["consecutive_losses"]
    assert not _check(g, balance=24.70, equity=56.14,
                      new_risk_money=0.30, open_count=1).allowed
    g.reset_halt()
    assert _check(g, balance=24.70, equity=56.14,
                  new_risk_money=0.30, open_count=1).allowed


def test_huge_halt_reason_capped_at_load(tmp_path):
    g = _g(tmp_path, _halted_raw(halt_reason="x" * 2_000_000))
    assert g.halted
    assert len(g.state["halt_reason"]) <= 2_000
    assert len(g.halt_detail(8_000.0)) < 3_000
