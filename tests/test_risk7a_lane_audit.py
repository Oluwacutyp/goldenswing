"""Risk degenerate round 7a audit (failing-first).

Headline shapes, all fail-open / crash on base:
- Config forgery through a lying ``__dict__``: a dict subclass
  whose ``get`` claims 0.99/100/100 governed the check at the
  claimed values although the stored config is the calibrated
  default; an evil str-subclass key claiming to be
  ``max_drawdown_pct`` did the same; a ``__dict__`` property
  that raises crashed the order path.
- TOCTOU flipping clock: ``today_fn`` answering today for the
  balance roll and tomorrow for the equity roll inside ONE
  check cleared a latched drawdown halt, re-anchored at the
  depressed equity and allowed new risk.  The same flip at
  construction (fresh-state day vs roll day) cleared it too.
- Lying date/datetime subclasses: stored 2026-12-16, claimed
  2026-12-17 via properties / ``astimezone`` — the day roll
  cleared the halt although the stored day never rolled.
- Respelled persisted keys past the round-6 normalizer:
  variation selector, punctuation-dotted, combining-mark and
  extra homoglyph (һ/ӏ) spellings of ``halted`` loaded as
  not-halted with no load error.
- Anchorless booked day: persisted ``day_start_balance=None``
  beside booked trades/realized loaded unhalted and anchored
  at the depressed balance (dd 0% inside a -20% day); the
  in-memory shape (outcome booked on a degenerate balance
  read, then a sane check) did the same.
- Corrupt bookkeeping (trades_today / day_realized /
  day_pnl_unknown unreadable, reset to 0) beside a bogus
  anchor re-enabled the bogus-anchor re-anchor that booked
  facts are supposed to block.
- ``state_corrupt`` among halt causes with ``halted=false``
  was wiped as stale display state unless it was the ONLY
  cause — unknown halt status read open.
- Inflated recovery: equity AND balance both unit-inflated
  (100x the day anchor) recovery-cleared a latched halt;
  the 20x broken-read rule only compared equity to balance,
  never to the anchor it must recover against.
"""
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution.risk import RiskConfig, RiskGuards

TODAY = date(2026, 12, 16)
TOMORROW = date(2026, 12, 17)


def _g(tmp_path, raw=None, cfg=None, today_fn=None):
    path = tmp_path / "risk.json"
    if raw is not None:
        path.write_text(
            raw if isinstance(raw, str) else json.dumps(raw))
    return RiskGuards(path, cfg,
                      today_fn=today_fn or (lambda: TODAY))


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


# ---------------------------------------------------- config forgery
class _EvilDict(dict):
    """Stored config is the default; get() claims weak limits."""

    def get(self, key, default=None):
        claims = {"max_drawdown_pct": 0.99,
                  "max_consecutive_losses": 100,
                  "max_positions": 100,
                  "max_total_risk_pct": 1.0,
                  "require_stops": False}
        return claims.get(key, default)


def test_lying_dict_config_never_weakens(tmp_path):
    cfg = RiskConfig()
    cfg.__dict__ = _EvilDict(cfg.__dict__)
    assert cfg.sanitized() == RiskConfig()
    g = _g(tmp_path, _raw(), cfg=cfg)
    dec = _check(g, balance=8_000.0, equity=8_000.0, open_count=50)
    assert not dec.allowed and g.halted


def test_forged_sanitized_lying_dict_never_weakens(tmp_path):
    class Forged:
        def sanitized(self):
            cfg = RiskConfig()
            cfg.__dict__ = _EvilDict(cfg.__dict__)
            return cfg

    g = _g(tmp_path, _raw())
    g.cfg = Forged()
    dec = _check(g, balance=8_000.0, equity=8_000.0, open_count=50)
    assert not dec.allowed and g.halted


def test_evil_key_config_never_weakens(tmp_path):
    class EvilKey(str):
        def __new__(cls):
            return super().__new__(cls, "zzz")

        def __hash__(self):
            return hash("max_drawdown_pct")

        def __eq__(self, other):
            return other == "max_drawdown_pct"

    cfg = RiskConfig()
    stored = {k: v for k, v in cfg.__dict__.items()
              if k != "max_drawdown_pct"}
    stored[EvilKey()] = 0.99
    cfg.__dict__ = stored
    assert cfg.sanitized().max_drawdown_pct == 0.15
    g = _g(tmp_path, _raw(), cfg=cfg)
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed
    assert g.halted


def test_raising_dict_config_never_crashes(tmp_path):
    class RaisingCfg(RiskConfig):
        @property
        def __dict__(self):
            raise RuntimeError("boom")

    class Forged:
        def sanitized(self):
            return RaisingCfg.__new__(RaisingCfg)

    g = _g(tmp_path, _raw())
    g.cfg = Forged()
    dec = _check(g, balance=8_000.0, equity=8_000.0, open_count=50)
    assert not dec.allowed and g.halted


def test_decimal_fraction_config_binds_defaults(tmp_path):
    cfg = RiskConfig(max_drawdown_pct=Decimal("0.99"),
                     max_positions=Fraction(100, 1),
                     max_consecutive_losses=Decimal(100))
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_positions == 3
    assert cfg.max_consecutive_losses == 6
    g = _g(tmp_path, _raw(), cfg=cfg)
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed


# ------------------------------------------------- flipping clock
def test_flipping_clock_inside_check_never_clears(tmp_path):
    g = _g(tmp_path, _halted())
    answers = [TODAY, TOMORROW, TOMORROW, TOMORROW]
    g._today_fn = lambda: answers.pop(0) if answers else TOMORROW
    dec = _check(g, balance=8_000.0, equity=8_000.0)
    assert not dec.allowed and g.halted
    assert g.state["day"] == "2026-12-16"
    assert g.state["day_start_balance"] == 10_000.0


def test_flipping_clock_at_construction_never_clears(tmp_path):
    answers = [TODAY, TOMORROW, TOMORROW, TOMORROW]
    g = _g(tmp_path, _halted(),
           today_fn=lambda: answers.pop(0) if answers else TOMORROW)
    assert g.halted
    assert g.state["day"] == "2026-12-16"


def test_genuine_day_roll_still_clears_drawdown_halt(tmp_path):
    g = _g(tmp_path, _halted(day="2026-12-15"),
           today_fn=lambda: TODAY)
    assert not g.halted
    assert _check(g, balance=8_000.0, equity=8_000.0).allowed


class _LyingDate(date):
    @property
    def day(self):
        return 17


def test_lying_date_subclass_reads_stored(tmp_path):
    g = _g(tmp_path, _halted(),
           today_fn=lambda: _LyingDate(2026, 12, 16))
    assert g.halted
    assert g.state["day"] == "2026-12-16"
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed


class _LyingDateTime(datetime):
    @property
    def day(self):
        return 17

    def astimezone(self, tz=None):
        return datetime(2026, 12, 17, 12, tzinfo=timezone.utc)


def test_lying_datetime_subclass_reads_stored(tmp_path):
    stamp = _LyingDateTime(2026, 12, 16, 12, tzinfo=timezone.utc)
    g = _g(tmp_path, _halted(), today_fn=lambda: stamp)
    assert g.halted
    assert g.state["day"] == "2026-12-16"


# ------------------------------------------------ respelled keys
@pytest.mark.parametrize("key", [
    "halted\ufe0f", "halted.", "h.a.l.t.e.d", "halted\u0301",
    "һalted", "haӏted", "ha1ted", "halted/",
    "day_start_balance.", "consecutive_losses\ufe0f"])
def test_respelled_critical_key_fails_closed(tmp_path, key):
    raw = _raw()
    raw[key] = True
    g = _g(tmp_path, raw)
    assert g.halted, key
    assert "state_corrupt" in g.state["halt_causes"], key
    assert not _check(g, balance=9_500.0, equity=9_500.0).allowed


def test_duplicate_respelled_halted_never_opens(tmp_path):
    raw = _raw()
    raw["halted\ufe0f"] = True
    g = _g(tmp_path, raw)
    assert g.halted
    assert not _check(g).allowed


# ------------------------------------------- anchorless booked day
@pytest.mark.parametrize("over", [
    {"day_start_balance": None, "trades_today": 3,
     "day_realized": -2_000.0},
    {"day_start_balance": None, "day_pnl_unknown": 2},
    {"day_start_balance": None, "day_realized": -2_000.0},
])
def test_anchorless_booked_day_fails_closed(tmp_path, over):
    g = _g(tmp_path, _raw(**over))
    assert g.halted
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g, balance=8_000.0, equity=8_000.0).allowed
    # Human reset is the exit.
    g.reset_halt()
    assert _check(g, balance=8_000.0, equity=8_000.0).allowed


def test_anchorless_fresh_day_still_anchors(tmp_path):
    g = _g(tmp_path, _raw(day_start_balance=None,
                          week_start_balance=None))
    assert not g.halted
    assert _check(g, balance=8_000.0, equity=8_000.0).allowed
    assert g.state["day_start_balance"] == 8_000.0


def test_yesterdays_anchorless_booked_day_rolls_clear(tmp_path):
    g = _g(tmp_path, _raw(day="2026-12-15",
                          day_start_balance=None,
                          trades_today=3, day_realized=-2_000.0))
    assert not g.halted
    assert _check(g, balance=8_000.0, equity=8_000.0).allowed


def test_outcome_on_degenerate_balance_never_anchors_depressed(
        tmp_path):
    g = _g(tmp_path, _raw(day_start_balance=None,
                          week_start_balance=None))
    g.record_outcome(-2_000.0, float("nan"))
    dec = _check(g, balance=8_000.0, equity=8_000.0)
    assert not dec.allowed and g.halted
    assert "state_corrupt" in g.state["halt_causes"]


# --------------------------------- corrupt bookkeeping / bogus anchor
@pytest.mark.parametrize("over", [
    {"trades_today": "junk"}, {"day_realized": "junk"},
    {"day_pnl_unknown": "junk"}, {"trades_today": -5},
    {"day_realized": None},
])
def test_corrupt_bookkeeping_never_reanchors_bogus(tmp_path, over):
    g = _g(tmp_path, _raw(day_start_balance=0.01, **over))
    assert g.halted, over
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g, balance=10_000.0, equity=10_000.0).allowed


def test_corrupt_bookkeeping_sane_anchor_still_loads(tmp_path):
    # Bookkeeping-only corruption beside a sane anchor is a
    # load_error, not a halt: realized P/L never halts.
    g = _g(tmp_path, _raw(trades_today="junk"))
    assert not g.halted and g.load_error
    assert _check(g).allowed


def test_bogus_anchor_booked_never_masks_breach(tmp_path):
    # Tiny anchor + booked trades + sane balance: the anchor
    # cannot represent the day, and re-anchoring is blocked by
    # the booked facts — fail closed, never dd-negative open.
    g = _g(tmp_path, _raw(day_start_balance=0.01, trades_today=3,
                          day_realized=-2_000.0))
    dec = _check(g, balance=8_000.0, equity=8_000.0)
    assert not dec.allowed and g.halted
    assert "state_corrupt" in g.state["halt_causes"]


# -------------------------------------------- corrupt cause mixed
@pytest.mark.parametrize("causes", [
    ["state_corrupt", "drawdown"],
    ["drawdown", "state_corrupt"],
    ["state_corrupt", "consecutive_losses"],
])
def test_state_corrupt_cause_unhalted_fails_closed(tmp_path, causes):
    g = _g(tmp_path, _raw(halt_causes=causes))
    assert g.halted, causes
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g, balance=9_500.0, equity=9_500.0).allowed


# ---------------------------------------------- inflated recovery
def test_both_reads_inflated_never_clears(tmp_path):
    g = _g(tmp_path, _halted())
    assert g.note_equity(950_000.0, balance=950_000.0) is False
    assert g.halted
    assert not _check(g, balance=950_000.0,
                      equity=950_000.0).allowed
    # A sane genuine recovery still clears afterwards.
    assert g.note_equity(9_500.0, balance=9_500.0) is True
    assert not g.halted


def test_tiny_sane_anchor_inflated_recovery_never_clears(tmp_path):
    g = _g(tmp_path, _halted(day_start_balance=1.0))
    assert g.note_equity(9_500.0, balance=9_500.0) is False
    assert g.halted


def test_decimal_fraction_equity_never_clears(tmp_path):
    g = _g(tmp_path, _halted())
    assert g.note_equity(Decimal(9500), balance=8_000.0) is False
    assert g.note_equity(Fraction(9500, 1), balance=8_000.0) is False
    assert g.halted


# ------------------------------------------------ composed rehearsal
def test_composed_latch_degenerate_exact10_genuine_clear(tmp_path):
    g = _g(tmp_path, _raw())
    # Latch at the 15% breach.
    assert not _check(g, balance=8_500.0, equity=8_500.0).allowed
    assert g.halted
    # Degenerate / inflated / flipping reads never clear it.
    assert g.note_equity(Decimal(9500), balance=8_500.0) is False
    assert g.note_equity(950_000.0, balance=950_000.0) is False
    answers = [TODAY, TOMORROW, TOMORROW]
    g._today_fn = lambda: answers.pop(0) if answers else TOMORROW
    assert not _check(g, balance=8_500.0, equity=8_500.0).allowed
    g._today_fn = lambda: TODAY
    assert g.halted
    # Exactly 10% holds; genuine recovery below 10% clears.
    assert g.note_equity(9_000.0, balance=9_000.0) is False
    assert g.halted
    assert g.note_equity(9_001.0, balance=9_001.0) is True
    assert not g.halted
    assert _check(g, balance=9_001.0, equity=9_001.0).allowed
    # Restart sees the cleared state, anchor intact.
    g2 = _g(tmp_path)
    assert not g2.halted
    assert g2.state["day_start_balance"] == 10_000.0
