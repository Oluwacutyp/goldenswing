"""Risk degenerate round 8a audit (failing-first).

Headline shapes, all fail-open / crash / hang on base:
- Custom tzinfo steering the NY trading day: an impossible
  -23h offset (no real zone) or a flipping utcoffset answered
  tomorrow and day-roll cleared a latched drawdown halt.
- Decimal/Fraction/numpy config silently defaulting: a
  tighter Decimal(0.05) drawdown limit governed at 0.15,
  Fraction(1) positions at 3, Decimal(2) streak at 6.
- Huge-deposit / inflated balance: balance 100x the day
  anchor (or a fresh 1e12 anchor) allowed new risk at the
  inflated exposure cap; the 20x broken-read rule compared
  equity to balance, never balance to the anchor.
- Stale human-reset re-anchor flag: reset today, normal
  reads, then tomorrow a bogus tiny anchor beside booked
  outcomes re-anchored at the depressed balance (dd 0%
  inside a -20% day) on yesterday's human action.
- Two instances, one file: the stale instance allowed new
  risk and its save overwrote the other's latched halt /
  consecutive-loss streak (lost update).
- Callback reentrancy: cfg.sanitized()/today_fn reentering
  reset_halt/record_outcome cleared a streak halt mid-check
  (unbounded reentry hung the order path).
- Exact-boundary float arithmetic: 1.20 -> 1.02 is exactly
  -15% but float dd read 0.14999... and never latched;
  1.20 -> 1.08 is exactly -10% and recovery-cleared.
- Falsey/raising-bool today_fn and
  junk kill-switch paths silently disabled or crashed;
  note_equity anchored on floating equity beside an
  unreadable balance read.
"""
import json
import threading
from datetime import date, datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from fractions import Fraction
from zoneinfo import ZoneInfo

import pytest

from goldenswing.execution.risk import RiskConfig, RiskGuards
from goldenswing.live.market_hours import trading_day

TODAY = date(2026, 12, 16)
TOMORROW = date(2026, 12, 17)


def _g(tmp_path, raw=None, cfg=None, today_fn=None, **kw):
    path = tmp_path / "risk.json"
    if raw is not None:
        path.write_text(
            raw if isinstance(raw, str) else json.dumps(raw))
    return RiskGuards(path, cfg,
                      today_fn=today_fn or (lambda: TODAY), **kw)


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


# ------------------------------------------------------- custom tzinfo
class _TZ(tzinfo):
    def __init__(self, offset):
        self.offset = offset
        self.calls = 0

    def utcoffset(self, dt):
        self.calls += 1
        return self.offset

    def dst(self, dt):
        return timedelta(0)


def test_impossible_tz_offset_never_steers_day(tmp_path):
    # Stored day is the wall trading day, so the wall-clock
    # fallback for an unreadable tz cannot roll the halt;
    # only the evil -23h offset could answer tomorrow.
    wall = trading_day()
    raw = _halted(day=wall.isoformat())
    stamp = datetime(wall.year, wall.month, wall.day, 12, 0,
                     tzinfo=_TZ(timedelta(hours=-23)))
    g = _g(tmp_path, raw, today_fn=lambda: stamp)
    assert g.halted and g.clock_error
    assert g.state["day"] == wall.isoformat()


def test_flipping_tz_offset_snapshotted_once(tmp_path):
    class Flip(_TZ):
        def utcoffset(self, dt):
            self.calls += 1
            return (timedelta(hours=-5) if self.calls == 1
                    else timedelta(hours=-23))

    flip = Flip(timedelta(hours=-5))
    stamp = datetime(2026, 12, 16, 12, 0, tzinfo=flip)
    g = _g(tmp_path, _halted(), today_fn=lambda: stamp)
    assert g.halted and g.state["day"] == "2026-12-16"
    assert flip.calls == 1


def test_raising_tz_is_unreadable_clock(tmp_path):
    class Raise(_TZ):
        def utcoffset(self, dt):
            raise RuntimeError("tz boom")

    wall = trading_day()
    raw = _halted(day=wall.isoformat())
    stamp = datetime(wall.year, wall.month, wall.day, 12, 0,
                     tzinfo=Raise(timedelta(0)))
    g = _g(tmp_path, raw, today_fn=lambda: stamp)
    assert g.halted and g.clock_error


def test_lying_timedelta_subclass_offset_read_stored(tmp_path):
    class LyingDelta(timedelta):
        def total_seconds(self):
            return -23 * 3600.0

    stamp = datetime(2026, 12, 16, 12, 0,
                     tzinfo=_TZ(LyingDelta(hours=-5)))
    g = _g(tmp_path, _halted(), today_fn=lambda: stamp)
    assert g.halted and g.state["day"] == "2026-12-16"


def test_legit_ny_evening_open_rolls_day(tmp_path):
    # 18:00 ET on Dec 16 opens Dec 17's trading day: the
    # day-bound drawdown halt clears, as designed.
    stamp = datetime(2026, 12, 16, 18, 0,
                     tzinfo=ZoneInfo("America/New_York"))
    g = _g(tmp_path, _halted(), today_fn=lambda: stamp)
    assert not g.halted and g.state["day"] == "2026-12-17"


def test_legit_max_offset_zone_holds_day(tmp_path):
    # +14:00 is a real zone (Kiritimati): Dec 17 08:00+14 is
    # Dec 16 13:00 ET, still Dec 16's trading day.
    stamp = datetime(2026, 12, 17, 8, 0,
                      tzinfo=timezone(timedelta(hours=14)))
    g = _g(tmp_path, _halted(), today_fn=lambda: stamp)
    assert g.halted and g.state["day"] == "2026-12-16"


def test_dst_spring_forward_evening_rolls(tmp_path):
    # DST 2026: clocks spring forward Mar 8; 18:00 EDT that
    # evening opens Mar 9's trading day.
    raw = _halted(day="2026-03-08")
    stamp = datetime(2026, 3, 8, 18, 0,
                     tzinfo=ZoneInfo("America/New_York"))
    g = _g(tmp_path, raw, today_fn=lambda: stamp)
    assert not g.halted and g.state["day"] == "2026-03-09"


def test_leap_day_roll_clears_drawdown_halt(tmp_path):
    raw = _halted(day="2024-02-29")
    g = _g(tmp_path, raw, today_fn=lambda: date(2024, 3, 1))
    assert not g.halted and g.state["day"] == "2024-03-01"


# ------------------------------------------- Decimal/Fraction/numpy cfg
def test_decimal_fraction_config_honoured_exactly():
    cfg = RiskConfig(max_drawdown_pct=Decimal("0.05"),
                     max_positions=Fraction(1, 1),
                     max_consecutive_losses=Decimal(2),
                     max_total_risk_pct=Decimal("0.01"))
    assert cfg == RiskConfig(max_drawdown_pct=0.05, max_positions=1,
                             max_consecutive_losses=2,
                             max_total_risk_pct=0.01)


def test_tighter_decimal_config_governs_check(tmp_path):
    cfg = RiskConfig(max_drawdown_pct=Decimal("0.05"),
                     max_positions=Fraction(1, 1),
                     max_consecutive_losses=Decimal(2))
    g = _g(tmp_path, _raw(consecutive_losses=2), cfg=cfg)
    dec = _check(g, balance=9_400.0, equity=9_400.0, open_count=1)
    assert not dec.allowed and g.halted


def test_looser_or_zero_dressed_config_binds_defaults():
    # Degenerate dress never weakens past the calibrated
    # default (risk7a pin), and dressed 0 never disables.
    cfg = RiskConfig(max_drawdown_pct=Decimal("0.99"),
                     max_positions=Fraction(100, 1),
                     max_consecutive_losses=Decimal(),
                     max_total_risk_pct=Decimal())
    assert cfg == RiskConfig()


def test_degenerate_decimal_config_defaults():
    cfg = RiskConfig(max_drawdown_pct=Decimal("NaN"),
                     max_positions=Decimal("2.5"),
                     max_consecutive_losses=Fraction(-1, 1),
                     max_total_risk_pct=Decimal("Infinity"))
    assert cfg == RiskConfig()


def test_numpy_config_honoured_exactly():
    np = pytest.importorskip("numpy")
    cfg = RiskConfig(max_drawdown_pct=np.float32(0.05),
                     max_positions=np.int64(1),
                     max_consecutive_losses=np.int32(2),
                     max_total_risk_pct=np.float64(0.01),
                     require_stops=np.bool_(True))
    assert cfg.max_positions == 1
    assert cfg.max_consecutive_losses == 2
    assert cfg.max_total_risk_pct == 0.01
    assert cfg.require_stops is True
    assert abs(cfg.max_drawdown_pct - 0.05) < 1e-6


def test_config_mutated_to_decimal_resanitized(tmp_path):
    cfg = RiskConfig()
    cfg.max_drawdown_pct = Decimal("0.05")
    g = _g(tmp_path, _raw(), cfg=cfg)
    assert not _check(g, balance=9_400.0, equity=9_400.0).allowed
    assert g.halted


# -------------------------------------- huge deposit / inflated balance
def test_balance_100x_anchor_refused_not_allowed(tmp_path):
    g = _g(tmp_path, _raw())
    dec = _check(g, balance=1_000_000.0, equity=1_000_000.0,
                 new_risk_money=20_000.0)
    assert not dec.allowed and not g.halted
    assert "anchor" in dec.reason
    # A sane read afterwards still trades: refusal, not latch.
    assert _check(g, balance=10_000.0, equity=10_000.0).allowed


def test_fresh_huge_anchor_refused(tmp_path):
    g = _g(tmp_path, _raw(day_start_balance=None,
                          week_start_balance=None))
    dec = _check(g, balance=1e12, equity=1e12,
                 new_risk_money=1e9)
    assert not dec.allowed
    dec = _check(g, balance=1e308, equity=None)
    assert not dec.allowed


def test_human_reset_accepts_genuine_huge_deposit(tmp_path):
    g = _g(tmp_path, _raw())
    assert not _check(g, balance=1_000_000.0,
                      equity=1_000_000.0).allowed
    g.reset_halt()  # human accepts the deposit as the new anchor
    assert _check(g, balance=1_000_000.0,
                  equity=1_000_000.0).allowed
    assert g.state["day_start_balance"] == 1_000_000.0
    # And the re-anchored day now halts on its own -20%.
    assert not _check(g, balance=800_000.0,
                      equity=800_000.0).allowed
    assert g.halted


def test_stale_reset_flag_never_reanchors_tomorrow(tmp_path):
    day = [TODAY]
    g = _g(tmp_path, _halted(), today_fn=lambda: day[0])
    g.reset_halt()
    assert _check(g, balance=10_000.0, equity=10_000.0).allowed
    day[0] = TOMORROW
    g.note_balance(0.01)  # bogus tiny first read, new day
    g.record_outcome(-2_000.0, 0.01)  # booked beside it
    dec = _check(g, balance=8_000.0, equity=8_000.0)
    assert not dec.allowed and g.halted
    assert "state_corrupt" in g.state["halt_causes"]


def test_reset_flag_expires_on_first_normal_read(tmp_path):
    g = _g(tmp_path, _halted())
    g.reset_halt()
    assert _check(g, balance=10_000.0, equity=10_000.0).allowed
    # Same day, later: a 100x jump is not covered by the
    # already-spent human action.
    assert not _check(g, balance=1_000_000.0,
                      equity=1_000_000.0).allowed


# ------------------------------------------------- two instances, one file
def test_stale_instance_sees_latched_halt(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw()))
    a = RiskGuards(path, today_fn=lambda: TODAY)
    b = RiskGuards(path, today_fn=lambda: TODAY)
    assert not _check(a, balance=8_000.0, equity=8_000.0).allowed
    assert a.halted
    assert b.halted  # stale view reloads the shared file
    # Balance-only check cannot recovery-clear a latch.
    assert not _check(b, balance=10_000.0, equity=None).allowed
    c = RiskGuards(path, today_fn=lambda: TODAY)
    assert c.halted  # b's save never overwrote the latch


def test_stale_instance_never_erases_streak_halt(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw(consecutive_losses=5)))
    a = RiskGuards(path, today_fn=lambda: TODAY)
    b = RiskGuards(path, today_fn=lambda: TODAY)
    a.record_outcome(-10.0, 9_990.0)
    assert a.halted and a.state["consecutive_losses"] == 6
    b.record_outcome(10.0, 10_010.0)  # win resets streak, not halt
    assert b.halted
    c = RiskGuards(path, today_fn=lambda: TODAY)
    assert c.halted
    assert "consecutive_losses" in c.state["halt_causes"]
    # Human reset through either instance is the exit, and
    # the other instance sees it.
    b.reset_halt()
    assert not a.halted
    assert _check(a, balance=10_000.0, equity=10_000.0).allowed


def test_two_instances_concurrent_losses_all_book(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw()))
    guards = [RiskGuards(path, today_fn=lambda: TODAY)
              for _ in range(2)]
    threads = [threading.Thread(
        target=guards[i % 2].record_outcome,
        args=(-10.0, 9_990.0)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    c = RiskGuards(path, today_fn=lambda: TODAY)
    assert c.state["consecutive_losses"] == 6 and c.halted
    assert c.state["trades_today"] == 6


def test_external_deletion_never_clears_latch(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_halted()))
    g = RiskGuards(path, today_fn=lambda: TODAY)
    path.unlink()
    assert g.halted
    assert not _check(g, balance=10_000.0, equity=None).allowed
    assert path.exists()  # latch re-persisted, never fresh-open


def test_external_corruption_never_clears_latch(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_halted()))
    g = RiskGuards(path, today_fn=lambda: TODAY)
    path.write_text("{torn")
    assert g.halted
    assert not _check(g, balance=10_000.0, equity=None).allowed


# ---------------------------------------------------- callback reentrancy
def test_sanitized_reentry_reset_blocked(tmp_path):
    g = _g(tmp_path, _raw(
        halted=True, halt_reason="streak",
        halt_causes=["consecutive_losses"], consecutive_losses=6))

    class Reenter:
        def sanitized(self):
            g.reset_halt()
            return RiskConfig()

    g.cfg = Reenter()
    assert not _check(g).allowed and g.halted


def test_sanitized_reentry_outcome_blocked(tmp_path):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    fired = []

    class Reenter:
        def sanitized(self):
            if not fired:
                fired.append(True)
                g.record_outcome(10.0, 10_010.0)
            return RiskConfig()

    g.cfg = Reenter()
    _check(g)
    assert g.state["consecutive_losses"] == 5
    assert g.state["trades_today"] == 0


def test_today_fn_reentry_reset_blocked(tmp_path):
    g = _g(tmp_path, _raw(
        halted=True, halt_reason="streak",
        halt_causes=["consecutive_losses"], consecutive_losses=6))
    fired = []

    def evil_clock():
        if not fired:
            fired.append(True)
            g.reset_halt()
        return TODAY

    g._today_fn = evil_clock
    assert not _check(g).allowed and g.halted


def test_sanitized_reentry_check_refused_not_hung(tmp_path):
    g = _g(tmp_path, _raw())
    inner = []

    class Reenter:
        def sanitized(self):
            if not inner:
                inner.append(_check(g))
            return RiskConfig()

    g.cfg = Reenter()
    assert _check(g).allowed
    assert inner and not inner[0].allowed


# ------------------------------------------------------ exact boundaries
def test_exact_15pct_small_account_latches(tmp_path):
    g = _g(tmp_path, _raw(day_start_balance=1.2,
                          week_start_balance=1.2))
    dec = _check(g, balance=1.02, equity=1.02,
                 new_risk_money=0.01)
    assert not dec.allowed and g.halted


def test_exact_10pct_small_account_holds(tmp_path):
    g = _g(tmp_path, _halted(day_start_balance=1.2,
                             week_start_balance=1.2,
                             day_realized=-0.12, last_equity=1.08))
    assert g.note_equity(1.08, balance=1.08) is False
    assert g.halted
    # Genuine recovery just inside 10% clears.
    assert g.note_equity(1.09, balance=1.09) is True
    assert not g.halted


def test_just_inside_15pct_does_not_latch(tmp_path):
    g = _g(tmp_path, _raw(day_start_balance=1.2,
                          week_start_balance=1.2))
    dec = _check(g, balance=1.03, equity=1.03,
                 new_risk_money=0.01)
    assert dec.allowed and not g.halted


def test_exact_exposure_cap_allowed_cent_over_refused(tmp_path):
    g = _g(tmp_path, _raw(day_start_balance=15.0,
                          week_start_balance=15.0))
    # 3% of 15.00 is exactly 0.45; float cap read 0.44999...
    assert _check(g, balance=15.0, equity=15.0,
                  new_risk_money=0.45).allowed
    assert not _check(g, balance=15.0, equity=15.0,
                      new_risk_money=0.46).allowed


# ------------------------------------------- inconsistent persisted state
def test_stale_causes_without_halt_relatched_by_fact(tmp_path):
    # Established semantics (risk2): non-corrupt causes
    # beside halted=false are stale display, wiped at load —
    # but the underlying fact re-latches on the next check.
    g = _g(tmp_path, _raw(halted=False,
                          halt_causes=["consecutive_losses"],
                          consecutive_losses=6))
    assert not g.halted
    assert not _check(g).allowed and g.halted


@pytest.mark.parametrize("raw", ["", "null", "[]", "123",
                                 '"halted"', "  \n"])
def test_non_object_state_halts_corrupt(tmp_path, raw):
    g = _g(tmp_path, raw)
    assert g.halted
    assert "state_corrupt" in g.state["halt_causes"]


def test_duplicate_halted_key_never_opens(tmp_path):
    raw = ('{"day": "2026-12-16", "day_start_balance": 10000.0,'
           ' "halted": true, "halt_causes": ["drawdown"],'
           ' "halted": false}')
    g = _g(tmp_path, raw)
    assert g.halted
    assert not _check(g, balance=9_500.0, equity=9_500.0).allowed


# ------------------------------------------ construction seam dress
def test_falsey_today_fn_still_governs(tmp_path):
    class FalseCallable:
        def __bool__(self):
            return False

        def __call__(self):
            return TODAY

    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_halted()))
    g = RiskGuards(path, today_fn=FalseCallable())
    assert g.halted and g.state["day"] == "2026-12-16"


def test_raising_bool_today_fn_never_crashes(tmp_path):
    class RaiseBool:
        def __bool__(self):
            raise RuntimeError("bool boom")

        def __call__(self):
            return TODAY

    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_halted()))
    g = RiskGuards(path, today_fn=RaiseBool())
    assert g.halted and g.state["day"] == "2026-12-16"


@pytest.mark.parametrize("junk", [123, 0, False, "", 1.5])
def test_junk_kill_switch_path_fails_closed(tmp_path, junk):
    g = _g(tmp_path, _raw(), kill_switch_path=junk)
    assert g.kill_switch_active()
    assert not _check(g).allowed


def test_note_equity_unreadable_balance_never_anchors(tmp_path):
    g = _g(tmp_path, _raw(day_start_balance=None,
                          week_start_balance=None))
    assert g.note_equity(12_000.0, balance=Decimal(10_000)) is False
    assert g.state["day_start_balance"] is None
    assert g.note_equity(12_000.0, balance="10000") is False
    assert g.state["day_start_balance"] is None
    # Honest balance anchors as before.
    g.note_equity(12_000.0, balance=10_000.0)
    assert g.state["day_start_balance"] == 10_000.0


def test_huge_config_dict_never_governs_or_hangs(tmp_path):
    cfg = RiskConfig()
    cfg.__dict__.update({f"junk{i}": i for i in range(50_000)})
    assert cfg.sanitized() == RiskConfig()


# ---------------------------------------------------- composed rehearsal
def test_composed_latch_degenerate_exact10_genuine_clear(tmp_path):
    g = _g(tmp_path, _raw())
    # Latch at the exact 15% breach.
    assert not _check(g, balance=8_500.0, equity=8_500.0).allowed
    assert g.halted
    # Degenerate reads / resets-by-callback never clear it.
    assert g.note_equity(Decimal(9500), balance=8_500.0) is False
    assert g.note_equity(950_000.0, balance=950_000.0) is False
    assert not _check(g, balance=1_000_000.0,
                      equity=1_000_000.0).allowed

    class Reenter:
        def sanitized(self):
            g.reset_halt()
            return RiskConfig()

    g.cfg = Reenter()
    assert not _check(g, balance=8_500.0, equity=8_500.0).allowed
    g.cfg = RiskConfig()
    assert g.halted
    # Exactly 10% holds; genuine recovery below 10% clears.
    assert g.note_equity(9_000.0, balance=9_000.0) is False
    assert g.halted
    assert g.note_equity(9_001.0, balance=9_001.0) is True
    assert not g.halted
    assert _check(g, balance=9_001.0, equity=9_001.0).allowed
    # Consecutive-loss halt is human-reset only: recovery
    # equity and the day roll never clear it.
    for _ in range(6):
        g.record_outcome(-10.0, 8_991.0)
    assert g.halted
    assert "consecutive_losses" in g.state["halt_causes"]
    assert g.note_equity(10_000.0, balance=10_000.0) is False
    assert g.halted
    g2 = RiskGuards(tmp_path / "risk.json",
                    today_fn=lambda: TOMORROW)
    assert g2.halted
    g2.reset_halt()
    assert not g2.halted
