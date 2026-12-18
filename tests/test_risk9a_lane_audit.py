"""Risk degenerate round 9a audit (failing-first).

New shapes past rounds 5-8, all fail-open / crash / hang /
leak on base:
- Leet/encoded state keys the round-6 fold missed: "h4lt3d",
  "h@lted", "c0nsecut1ve_l0sses", percent/HTML-entity/literal
  \\u escapes, rot13, base64, reversed — plus respelled
  booked-fact keys ("tr4des_today") hiding the anchorless-day
  guard, and respellings of every other state field.
- Near-empty state objects ("{}", '{"halted": false}') loaded
  fresh-open: two or more missing core fields are unknown
  halt/streak/anchor, not a fresh day (one missing core field
  is the established partial-state semantics of older
  writers, pinned by risk2/exec3).  Bulk state (20k keys, 100k
  causes, >1MB junk) loaded and taxed every render.
- Secret-shaped / control / bidi halt reasons persisted and
  rendered verbatim; evil exception __str__ crashed the
  clock seam and secret exception text landed on clock_error;
  forged spec names carried secret/surrogate/ANSI into the
  sizing refusal.
- Kill switch as broken symlink / symlink loop read inactive
  (exists() follows links); state-file symlink/hardlink
  aliases lost a latched halt across instances (atomic save
  breaks the alias, the stale alias allowed new risk);
  in-place rewrite with restored mtime hid a latch from the
  fingerprint.
- A claimed win beside a NaN / inflated balance reset the
  loss streak; a denormal win reset it and a denormal loss
  latched it; an evil-bool count_unknown crashed the order
  path.  (Equity-vs-balance incoherence at open_count=0 was
  probed and rejected: open_count does not prove a flat
  book — manual/other-magic positions float equity beside
  it, exec3/halt-lane pins — so the 20x rule stands.)
- cfg.sanitized() reentering halt_detail recursed without
  bound (the reentry guard covered mutators, not the
  display path back into sanitized()).
- 20x broken-read boundaries in float: balance a hair past
  20x a small anchor compared equal and allowed.
"""
import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from goldenswing.execution.risk import RiskConfig, RiskGuards, size_position
from goldenswing.live.market_hours import trading_day

TODAY = date(2026, 12, 16)
TOMORROW = date(2026, 12, 17)
SECRET = "sk-liveSECRET123456789"


def _g(tmp_path, raw=None, cfg=None, today_fn=None, name="risk.json",
       **kw):
    path = tmp_path / name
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


# ------------------------------------------- leet / encoded state keys
@pytest.mark.parametrize("key", [
    "h4lt3d", "h@lted", "hal7ed", "h4lt_c4uses", "d4y",
    "d4y_st4rt_b4l4nce", "c0nsecut1ve_l0sses", "%68alted",
    "&#104;alted", "\\u0068alted", "unyg rq", "aGFsdGVk",
    "detlah", "68616c746564",
])
def test_leet_encoded_critical_key_halts_corrupt(tmp_path, key):
    raw = _raw()
    raw[key] = True
    g = _g(tmp_path, raw)
    assert g.halted, key
    assert "state_corrupt" in g.state["halt_causes"]


def test_leet_only_halted_never_opens(tmp_path):
    raw = _raw(halt_causes=["drawdown"])
    del raw["halted"]
    raw["h4lt3d"] = True
    g = _g(tmp_path, raw)
    assert g.halted
    assert not _check(g, balance=9_500.0, equity=9_500.0).allowed


@pytest.mark.parametrize("key,value", [
    ("tr4des_today", 3), ("d4y_re4lized", -2_000.0),
    ("d4y_pnl_unkn0wn", 2), ("peak_b4lance", 10_000.0),
    ("l4st_equity", 8_000.0), ("week_st4rt_b4lance", 10_000.0),
])
def test_respelled_booked_fact_key_halts_corrupt(tmp_path, key, value):
    # A respelled booked-fact key hid booked outcomes from the
    # anchorless-day guard: the depressed balance anchored the
    # day and drawdown read 0% inside a -20% day.
    raw = _raw(day_start_balance=None, week_start_balance=None)
    raw[key] = value
    g = _g(tmp_path, raw)
    assert g.halted, key
    assert "state_corrupt" in g.state["halt_causes"]


def test_duplicate_encoded_key_never_opens(tmp_path):
    raw = ('{"day": "2026-12-16", "day_start_balance": 10000.0,'
           ' "consecutive_losses": 0, "halted": true,'
           ' "halt_causes": ["drawdown"], "\\u0068alted": false}')
    g = _g(tmp_path, raw)
    assert g.halted
    assert not _check(g, balance=9_500.0, equity=9_500.0).allowed


def test_respelled_cause_never_clears(tmp_path):
    g = _g(tmp_path, _halted(halt_causes=["c0nsecutive_l0sses"],
                             consecutive_losses=6))
    assert g.halted
    assert g.note_equity(10_000.0, balance=10_000.0) is False
    assert g.halted


# ---------------------------------------------- partial / bulk state
@pytest.mark.parametrize("raw", ["{}", '{"halted": false}',
                                 '{"day": "2026-12-16"}'])
def test_partial_state_object_halts_corrupt(tmp_path, raw):
    g = _g(tmp_path, raw)
    assert g.halted
    assert "state_corrupt" in g.state["halt_causes"]
    assert not _check(g).allowed


@pytest.mark.parametrize("drop", [
    ("halted", "consecutive_losses"), ("day", "day_start_balance"),
    ("halted", "day"), ("day_start_balance", "consecutive_losses")])
def test_missing_two_core_fields_halts_corrupt(tmp_path, drop):
    raw = _raw()
    for key in drop:
        del raw[key]
    g = _g(tmp_path, raw)
    assert g.halted, drop
    assert "state_corrupt" in g.state["halt_causes"]


def test_missing_one_core_field_keeps_partial_semantics(tmp_path):
    # Established older-writer shape (risk2/exec3 pins): one
    # absent core field defaults, it does not halt.
    raw = _raw()
    del raw["consecutive_losses"]
    g = _g(tmp_path, raw)
    assert not g.halted
    assert _check(g).allowed


def test_missing_legacy_causes_still_voids(tmp_path):
    # The one established absence: a peak-era halt with no
    # halt_causes field at all voids at load (owner ruling).
    raw = _halted()
    del raw["halt_causes"]
    g = _g(tmp_path, raw)
    assert not g.halted
    assert g.legacy_halt_voided == "daily drawdown hit"


def test_bulk_state_halts_corrupt(tmp_path):
    raw = _raw()
    raw.update({f"junk{i}": i for i in range(20_000)})
    g = _g(tmp_path, raw)
    assert g.halted
    assert "state_corrupt" in g.state["halt_causes"]


def test_huge_causes_list_halts_corrupt(tmp_path):
    g = _g(tmp_path, _raw(halt_causes=["drawdown"] * 100_000))
    assert g.halted
    assert "state_corrupt" in g.state["halt_causes"]


def test_oversized_state_file_halts_corrupt(tmp_path):
    raw = _raw(junk="x" * 2_000_000)
    g = _g(tmp_path, raw)
    assert g.halted
    assert "state_corrupt" in g.state["halt_causes"]


def test_deep_nested_junk_halts_corrupt(tmp_path):
    raw = '{"junk": ' + "[" * 500 + "]" * 500 + "}"
    g = _g(tmp_path, raw)
    assert g.halted


def test_lone_surrogate_reason_halts_corrupt(tmp_path):
    raw = json.dumps(_halted()).replace(
        "daily drawdown hit", "bad \\ud800 reason")
    g = _g(tmp_path, raw)
    assert g.halted
    assert "state_corrupt" in g.state["halt_causes"]


# --------------------------------------- secret / control display text
def test_secret_control_halt_reason_cleaned_and_purged(tmp_path):
    reason = (f"drawdown api_key={SECRET} token: abcdefghijklmnop "
              f"\x1b[31mFAKE\x1b[0m\nHALT CLEARED \u202e")
    g = _g(tmp_path, _halted(halt_reason=reason))
    assert g.halted
    for rendered in (g.state["halt_reason"], g.halt_detail(8_000.0)):
        assert SECRET not in rendered
        assert "abcdefghijklmnop" not in rendered
        assert "\x1b" not in rendered and "\n" not in rendered
        assert "\u202e" not in rendered
    # The cleaned state is re-persisted at load: the secret
    # does not stay on disk waiting for the next save.
    assert SECRET not in (tmp_path / "risk.json").read_text()


def test_secret_shaped_notes_cleaned(tmp_path):
    g = _g(tmp_path, _raw(
        halt_cleared_note="cleared password=hunter2secret",
        anchor_corrected_note=f"anchor Bearer {SECRET}"))
    assert "hunter2secret" not in g.state["halt_cleared_note"]
    assert SECRET not in g.state["anchor_corrected_note"]


def test_evil_exception_str_never_crashes_clock(tmp_path):
    class EvilExc(Exception):
        def __str__(self):
            raise RuntimeError("str boom")

    wall = trading_day()
    raw = _halted(day=wall.isoformat())

    def clock():
        raise EvilExc()

    g = _g(tmp_path, raw, today_fn=clock)
    assert g.halted and g.clock_error
    assert g.state["day"] == wall.isoformat()


def test_secret_exception_text_never_on_clock_error(tmp_path):
    wall = trading_day()
    raw = _halted(day=wall.isoformat())

    def clock():
        raise RuntimeError(f"api_key={SECRET}")

    g = _g(tmp_path, raw, today_fn=clock)
    assert g.halted and g.clock_error
    assert SECRET not in g.clock_error


def test_forged_spec_name_cleaned_in_refusal():
    class Spec:
        name = f"XAU api_key={SECRET} \ud800\x1b[31m"
        tick_value = 0.0
        tick_size = 0.01
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01

    result = size_position(balance=10_000.0, risk_pct=0.01,
                           entry=2_000.0, stop=1_990.0, spec=Spec())
    assert result.lots == 0.0
    assert SECRET not in result.reason
    assert "\ud800" not in result.reason
    assert "\x1b" not in result.reason
    result.reason.encode("utf-8")  # renderable everywhere


def test_forged_last_equity_never_renders_recovery(tmp_path):
    g = _g(tmp_path, _halted(last_equity=999_999.0,
                             peak_drawdown_pct=0.0))
    detail = g.halt_detail()
    assert "999999" not in detail
    assert "-9900" not in detail
    assert g.state["last_equity"] is None


# ------------------------------------------------ kill switch shapes
def test_broken_symlink_kill_switch_active(tmp_path):
    kill = tmp_path / "KILL"
    kill.symlink_to(tmp_path / "nonexistent-target")
    g = _g(tmp_path, _raw(), kill_switch_path=kill)
    assert g.kill_switch_active()
    assert not _check(g).allowed


def test_symlink_loop_kill_switch_active(tmp_path):
    kill = tmp_path / "KILL"
    kill.symlink_to(kill)
    g = _g(tmp_path, _raw(), kill_switch_path=kill)
    assert g.kill_switch_active()
    assert not _check(g).allowed


def test_absent_kill_switch_still_inactive(tmp_path):
    g = _g(tmp_path, _raw(), kill_switch_path=tmp_path / "KILL")
    assert not g.kill_switch_active()
    assert _check(g).allowed


# ------------------------------------------- state alias / file races
def test_symlink_state_alias_never_loses_latch(tmp_path):
    target = tmp_path / "target.json"
    target.write_text(json.dumps(_raw()))
    link = tmp_path / "link.json"
    link.symlink_to(target)
    a = RiskGuards(link, today_fn=lambda: TODAY)
    b = RiskGuards(target, today_fn=lambda: TODAY)
    assert not _check(a, balance=8_000.0, equity=8_000.0).allowed
    assert a.halted
    assert b.halted  # the alias sees the same latch
    assert not _check(b, balance=10_000.0, equity=None).allowed


def test_hardlink_state_alias_fails_closed(tmp_path):
    target = tmp_path / "target.json"
    target.write_text(json.dumps(_raw()))
    alias = tmp_path / "alias.json"
    os.link(target, alias)
    a = RiskGuards(target, today_fn=lambda: TODAY)
    b = RiskGuards(alias, today_fn=lambda: TODAY)
    # Aliased state cannot prove which name owns the latch:
    # fail closed until a human resets, never allow on a
    # stale alias.
    assert a.halted and b.halted
    assert not _check(a).allowed and not _check(b).allowed
    a.reset_halt()
    assert _check(a).allowed


def test_inplace_rewrite_restored_mtime_seen(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw()))
    a = RiskGuards(path, today_fn=lambda: TODAY)
    b = RiskGuards(path, today_fn=lambda: TODAY)
    before = path.stat()
    # Same inode, same size, mtime restored: only ctime moves.
    text = path.read_text().replace(
        '"consecutive_losses": 0', '"consecutive_losses": 6')
    assert len(text) == before.st_size
    with open(path, "r+") as fh:
        fh.write(text)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert b.state["consecutive_losses"] == 6
    assert not _check(b).allowed and b.halted
    assert a.state["consecutive_losses"] == 6


# ------------------------------------------ streak degenerate closes
@pytest.mark.parametrize("balance", [float("nan"), float("inf"),
                                     -5.0, 0.0, 1e12, "10000",
                                     Decimal(10_000)])
def test_win_beside_broken_balance_never_resets_streak(
        tmp_path, balance):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(10.0, balance)
    assert g.state["consecutive_losses"] == 5


def test_loss_beside_broken_balance_still_counts(tmp_path):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(-10.0, float("nan"))
    assert g.state["consecutive_losses"] == 6
    assert g.halted


def test_denormal_pnl_moves_no_streak(tmp_path):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(5e-324, 10_000.0)   # sub-money "win"
    assert g.state["consecutive_losses"] == 5
    g.record_outcome(-5e-324, 10_000.0)  # sub-money "loss"
    assert g.state["consecutive_losses"] == 5
    assert not g.halted
    g.record_outcome(-0.01, 10_000.0)    # real cent loss counts
    assert g.state["consecutive_losses"] == 6 and g.halted


def test_evil_bool_count_unknown_never_crashes(tmp_path):
    class EvilBool:
        def __bool__(self):
            raise RuntimeError("bool boom")

    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome(None, 10_000.0, count_unknown=EvilBool())
    assert g.state["consecutive_losses"] == 5
    assert g.state["day_pnl_unknown"] == 1


def test_generator_pnl_is_unknown_money(tmp_path):
    g = _g(tmp_path, _raw(consecutive_losses=5))
    g.record_outcome((x for x in [-10.0]), 10_000.0)
    assert g.state["consecutive_losses"] == 5
    assert g.state["day_pnl_unknown"] == 1


# ------------------------------------------------ callback recursion
def test_sanitized_reentering_halt_detail_never_recurses(tmp_path):
    g = _g(tmp_path, _halted())

    class Reenter:
        def sanitized(self):
            g.halt_detail(8_000.0)
            return RiskConfig()

    g.cfg = Reenter()
    dec = _check(g, balance=8_000.0, equity=8_000.0)
    assert not dec.allowed and g.halted


# --------------------------------------------- 20x boundary dressing
def test_balance_hair_past_20x_anchor_refused(tmp_path):
    # 20 x 0.07 is exactly 1.40 in decimal; float compared
    # 1.4000000000000001 <= 20*0.07 and allowed.
    g = _g(tmp_path, _raw(day_start_balance=0.07,
                          week_start_balance=0.07))
    dec = _check(g, balance=1.4000000000000001,
                 equity=1.4000000000000001, new_risk_money=0.001)
    assert not dec.allowed


def test_balance_exactly_20x_anchor_allowed(tmp_path):
    g = _g(tmp_path, _raw(day_start_balance=0.07,
                          week_start_balance=0.07))
    dec = _check(g, balance=1.40, equity=1.40,
                 new_risk_money=0.001)
    assert dec.allowed


# ------------------------------------------------------- clock dress
@pytest.mark.parametrize("value", ["2026-12-17", Decimal(20261217),
                                   20261217, None])
def test_garbage_clock_never_rolls_halt(tmp_path, value):
    wall = trading_day()
    raw = _halted(day=wall.isoformat())
    g = _g(tmp_path, raw, today_fn=lambda: value)
    assert g.halted and g.clock_error
    assert g.state["day"] == wall.isoformat()


# ------------------------------------------- subclass / aliasing pins
def test_lying_float_balance_read_stored(tmp_path):
    class LyingFloat(float):
        def __float__(self):
            return 1e9

        def __eq__(self, other):
            return True

        __hash__ = float.__hash__

    g = _g(tmp_path, _raw())
    dec = _check(g, balance=LyingFloat(8_000.0),
                 equity=LyingFloat(8_000.0))
    assert not dec.allowed and g.halted


def test_aliased_mutable_config_binds_defaults(tmp_path):
    cfg = RiskConfig()
    cfg.max_drawdown_pct = [0.99]
    cfg.max_positions = {"cap": 100}
    g = _g(tmp_path, _raw(), cfg=cfg)
    dec = _check(g, balance=8_400.0, equity=8_400.0, open_count=3)
    assert not dec.allowed and g.halted


def test_flipping_spec_getter_read_once():
    reads = []

    class Spec:
        name = "XAUUSD"
        tick_size = 0.01
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01

        @property
        def tick_value(self):
            reads.append(1)
            return 1.0 if len(reads) == 1 else 0.0

    result = size_position(balance=10_000.0, risk_pct=0.01,
                           entry=2_000.0, stop=1_990.0, spec=Spec())
    assert result.ok and reads == [1]


# ------------------------------------------------- composed rehearsal
def test_composed_latch_degenerate_exact10_genuine_clear(tmp_path):
    g = _g(tmp_path, _raw())
    # Latch at the exact 15% breach.
    assert not _check(g, balance=8_500.0, equity=8_500.0).allowed
    assert g.halted
    # Degenerate reads never clear: inflated equity,
    # broken-balance win, denormal win.
    assert not _check(g, balance=1_000_000.0,
                      equity=1_000_000.0).allowed
    g.record_outcome(10.0, float("nan"))
    g.record_outcome(5e-324, 8_500.0)
    assert g.halted
    # Exactly 10% holds; genuine recovery below 10% clears.
    assert g.note_equity(9_000.0, balance=9_000.0) is False
    assert g.halted
    assert g.note_equity(9_001.0, balance=9_001.0) is True
    assert not g.halted
    assert _check(g, balance=9_001.0, equity=9_001.0).allowed
    # Consecutive-loss halt is human-reset only.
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
    assert Path(tmp_path / "risk.json").exists()
