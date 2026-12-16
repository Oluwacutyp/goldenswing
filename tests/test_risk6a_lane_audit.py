"""Risk degenerate round 6a audit (failing-first).

Headline shapes, all fail-open on base:
- Lying float subclasses: ``_finite_num`` read the STORED value
  but every seam then converted with ``float(v)``, dispatching to
  ``__float__`` — balance/equity stored 8000 claiming 10000
  allowed new risk inside a -20% day, claimed equity cleared a
  latched halt, claimed P&L reset a loss streak, claimed open
  risk minted exposure headroom.
- Respelled persisted keys: ``{"Halted": true, ...}`` (case /
  space / zero-width / fullwidth / homoglyph / underscore
  variants) loaded as not-halted with causes discarded.
- Invalid critical persisted fields reset silently: a string
  consecutive_losses reset the streak to 0, a corrupt day anchor
  re-anchored at the depressed balance, respelled halt causes
  with halted=false read as no halt at all.
- Bogus tiny day anchor (cent / denormal) beside a latched
  drawdown halt: any sane equity read computed a hugely
  negative drawdown and recovery-cleared the latch.
- Forged config: sanitized() returning a RiskConfig subclass
  whose properties claim a 99% drawdown limit / 100 positions
  governed the check at the claimed values.
"""
import json
from datetime import date

import pytest

from goldenswing.execution.risk import RiskConfig, RiskGuards, drawdown_snapshot

TODAY = date(2026, 12, 16)


def _g(tmp_path, raw=None, cfg=None, today=TODAY):
    path = tmp_path / "risk.json"
    if raw is not None:
        path.write_text(json.dumps(raw))
    return RiskGuards(path, cfg, today_fn=lambda: today)


def _raw(**over):
    raw = {"day": "2026-12-16", "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51", "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _halted(**over):
    base = {"halted": True, "halt_reason": "daily drawdown hit",
            "halt_causes": ["drawdown"], "peak_drawdown_pct": 0.2,
            "last_equity": 8_000.0, "day_realized": -2_000.0,
            "trades_today": 3}
    base.update(over)
    return _raw(**base)


def _check(g, balance=10_000.0, equity=None, **kw):
    kw.setdefault("open_risk_money", 0.0)
    kw.setdefault("new_risk_money", 10.0)
    kw.setdefault("open_count", 0)
    return g.check_new_trade(balance=balance, equity=equity, **kw)


class LF(float):
    """Stored value is the truth; __float__ claims another."""

    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = float(claim)
        return obj

    def __float__(self):
        return self.claim


# ------------------------------------------------------- lying floats
def test_lying_balance_equity_never_masks_breach(tmp_path):
    g = _g(tmp_path, _raw())
    dec = _check(g, balance=LF(8_000, 10_000),
                 equity=LF(8_000, 10_000))
    assert not dec.allowed and g.halted
    assert g.state["day_start_balance"] == 10_000.0


def test_lying_equity_never_clears_latched_halt(tmp_path):
    g = _g(tmp_path, _halted())
    assert g.note_equity(LF(8_000, 9_500), balance=8_000.0) is False
    assert g.halted
    dec = _check(g, balance=8_000.0, equity=LF(8_000, 9_500))
    assert not dec.allowed and g.halted


def test_lying_pnl_never_resets_streak_or_books_claim(tmp_path):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(LF(-100, 100), 9_900.0)
    assert g.state["consecutive_losses"] == 6
    assert g.state["day_realized"] == -100.0
    assert g.halted  # 6th loss latches


def test_lying_risk_money_never_mints_headroom(tmp_path):
    g = _g(tmp_path, _raw())
    dec = _check(g, open_risk_money=LF(99_999, 0),
                 new_risk_money=LF(99_999, 0))
    assert not dec.allowed and "exposure" in dec.reason


def test_lying_snapshot_reads_stored(tmp_path):
    snap = drawdown_snapshot(day_start_balance=10_000.0,
                             balance=LF(8_000, 10_000), limit=0.15)
    assert snap["breached"] is True
    assert snap["drawdown_pct"] == pytest.approx(0.20)


def test_lying_anchor_read_never_anchors_at_claim(tmp_path):
    g = _g(tmp_path)
    g.note_balance(LF(100, 10_000))
    assert g.state["day_start_balance"] == 100.0


# ----------------------------------------------------- respelled keys
@pytest.mark.parametrize("key", [
    "Halted", "HALTED", "halted ", " halted", "halted\u200b",
    "\ufeffhalted", "ｈalted", "hаlted", "halt_ed", "halt-ed"])
def test_respelled_halted_key_fails_closed(tmp_path, key):
    raw = _halted()
    del raw["halted"]
    raw[key] = True
    g = _g(tmp_path, raw)
    assert g.halted, key
    assert "state_corrupt" in g.state["halt_causes"], key
    assert not _check(g, balance=9_500.0, equity=9_500.0).allowed


def test_duplicate_normalized_halted_key_fails_closed(tmp_path):
    raw = _raw()
    raw["Halted"] = True
    g = _g(tmp_path, raw)
    assert g.halted
    assert "state_corrupt" in g.state["halt_causes"]


@pytest.mark.parametrize("key", [
    "Day_Start_Balance", "day_start_balance ", "ｄay_start_balance"])
def test_respelled_anchor_key_fails_closed(tmp_path, key):
    raw = _raw()
    raw[key] = raw.pop("day_start_balance")
    g = _g(tmp_path, raw)
    assert g.halted, key
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed


def test_unknown_extra_key_still_loads_honest(tmp_path):
    g = _g(tmp_path, _raw(future_field={"x": 1}, note="hi"))
    assert not g.halted and g.load_error is None
    assert _check(g).allowed


# ------------------------------------------- invalid critical fields
@pytest.mark.parametrize("bad", ["6", 6.5, -6, True, [6], {"n": 6}])
def test_invalid_streak_never_resets_to_zero(tmp_path, bad):
    g = _g(tmp_path, _raw(consecutive_losses=bad))
    assert g.halted, bad
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g).allowed


@pytest.mark.parametrize("bad", ["10000", 0, -10_000.0, True, [1]])
def test_invalid_anchor_never_reanchors_depressed(tmp_path, bad):
    g = _g(tmp_path, _raw(day_start_balance=bad))
    assert g.halted, bad
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed


def test_yesterdays_invalid_anchor_still_rolls_clear(tmp_path):
    # Yesterday's corrupt anchor must not halt today: the day
    # roll resets it and today anchors honestly.
    g = _g(tmp_path, _raw(day="2026-12-15",
                          day_start_balance="junk"))
    assert not g.halted
    assert _check(g, balance=8_000.0, equity=8_000.0).allowed


@pytest.mark.parametrize("causes", [
    ["Drawdown"], ["drawdown "], ["drawdown\u200b"],
    ["ｄrawdown"], "drawdown", [123], ["banana"]])
def test_invalid_causes_fail_closed_even_unhalted(tmp_path, causes):
    g = _g(tmp_path, _raw(halt_causes=causes))
    assert g.halted, causes
    assert "state_corrupt" in g.state["halt_causes"]


def test_unparseable_day_fails_closed(tmp_path):
    g = _g(tmp_path, _raw(day="16/12/2026"))
    assert g.halted
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed


# ------------------------------------------------------- bogus anchor
@pytest.mark.parametrize("anchor", [5e-324, 1e-9, 0.01, 0.5])
def test_tiny_anchor_halt_never_recovery_clears(tmp_path, anchor):
    g = _g(tmp_path, _halted(day_start_balance=anchor))
    assert g.note_equity(9_500.0, balance=9_500.0) is False
    assert g.halted, anchor
    assert "state_corrupt" in g.state["halt_causes"], anchor
    assert not _check(g, balance=9_500.0, equity=9_500.0).allowed
    # Human reset is the exit; then honest trading resumes.
    g.reset_halt()
    assert _check(g, balance=9_500.0, equity=9_500.0).allowed


def test_small_account_genuine_recovery_still_clears(tmp_path):
    # Anchor $0.50, equity recovers to $0.48 (dd 4%): same
    # magnitude, genuine recovery — hysteresis clear stands.
    g = _g(tmp_path, _halted(day_start_balance=0.5))
    assert g.note_equity(0.48, balance=0.48) is True
    assert not g.halted


# ------------------------------------------------------- forged config
class _EvilCfg(RiskConfig):
    @property
    def max_positions(self):
        return 100

    @max_positions.setter
    def max_positions(self, value):
        pass

    @property
    def max_drawdown_pct(self):
        return 0.99

    @max_drawdown_pct.setter
    def max_drawdown_pct(self, value):
        pass


def test_forged_sanitized_config_never_weakens(tmp_path):
    class Forged:
        def sanitized(self):
            return _EvilCfg()

    g = _g(tmp_path, _raw())
    g.cfg = Forged()
    dec = _check(g, balance=8_000.0, equity=8_000.0, open_count=50)
    assert not dec.allowed and g.halted


def test_evil_config_instance_never_weakens(tmp_path):
    g = _g(tmp_path, _raw(), cfg=_EvilCfg())
    dec = _check(g, balance=8_000.0, equity=8_000.0, open_count=50)
    assert not dec.allowed and g.halted


def test_honest_custom_config_still_binds(tmp_path):
    cfg = RiskConfig(max_drawdown_pct=0.10, max_positions=1)
    g = _g(tmp_path, _raw(), cfg=cfg)
    assert not _check(g, balance=8_800.0, equity=8_800.0).allowed
    assert g.halted  # 12% >= custom 10% limit


# ------------------------------------------------- composed rehearsal
def test_composed_halt_latch_degenerate_reads_genuine_recovery(
        tmp_path):
    g = _g(tmp_path, _raw())
    # Breach exactly at the 15% limit latches.
    assert not _check(g, balance=8_500.0, equity=8_500.0).allowed
    assert g.halted
    # Degenerate / lying / inflated reads never clear it.
    assert g.note_equity(LF(8_000, 9_900), balance=8_000.0) is False
    assert g.note_equity(float("nan"), balance=8_000.0) is False
    assert g.note_equity(1e9, balance=8_000.0) is False
    assert not _check(g, balance=LF(8_000, 10_000),
                      equity=LF(8_000, 10_000)).allowed
    assert g.halted
    # Recovery to exactly 10% dd does NOT clear (hysteresis:
    # clears only BELOW 10%); just inside it does.
    assert g.note_equity(9_000.0, balance=9_000.0) is False
    assert g.halted
    assert g.note_equity(9_001.0, balance=9_001.0) is True
    assert not g.halted
    assert _check(g, balance=9_001.0, equity=9_001.0).allowed
    # Restart sees the cleared state, anchor intact.
    g2 = _g(tmp_path)
    assert not g2.halted
    assert g2.state["day_start_balance"] == 10_000.0
