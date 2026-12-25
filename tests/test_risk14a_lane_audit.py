"""Risk degenerate round 14a audit (failing-first).

Halt / drawdown latch core, new shapes past rounds 5-13:
- State dissent: drawdown-claim keys (daily_drawdown=0.20,
  pnl_pct=-20) and entry-block synonyms (circuit_open,
  close_only, entries_blocked) beside halted=false loaded
  open; phrase values ("entries are blocked", "account
  down 20%"), quadruple-base64 keys/phrases, braille /
  NATO / morse key dress loaded open; a halt_reason or
  cleared-note stating the breach beside halted=false was
  skipped as a critical key; peak_drawdown_pct>=15% (or a
  booked day_realized past -15%) with no recovery read
  beside halted=false opened; dressed halt_causes
  ("Drawdown", base64, bare string) read state_corrupt
  and never recovery-cleared.
- Container/wrapper/descriptor/generator TOCTOU: deque /
  array / bytearray / OrderedDict / namedtuple / namespace
  / stored-value and descriptor wrappers, custom iterables
  and numpy arrays stating a -20% equity never latched;
  a count generator / today_fn / sanitized / descriptor /
  forged numpy item mutating in-memory state, the active
  cfg/day snapshot, module globals or the decimal context,
  rewriting the state file unhalted, or deleting the kill
  switch cleared a latched halt mid-check.
- Fraction/Decimal/longdouble hairs: a Fraction equity a
  hair above the 15% line (1e-60) and a Decimal hair
  (1e-90) float/precision-rounded onto it and latched a
  phantom breach; a long numeric-string breach past the
  40-char dress cap never latched; a Fraction config limit
  a hair under 15% governed at 0.15; a Fraction count a
  hair under 3 is fractional book state, unreadable.
- Dressed equity/peak twins and honest paths preserved:
  plain hairs at exactly 15% latch / exactly 10% hold /
  a hair inside 10% clear; dressed recovery never clears;
  peak>=15% beside a recovered last_equity stays open;
  honest synonym-off and small-drawdown extras stay open.
"""
import base64
import json
import math
import os
from array import array
from collections import OrderedDict, deque, namedtuple
from datetime import date
from decimal import Decimal, getcontext
from fractions import Fraction
from types import SimpleNamespace

import pytest

from goldenswing.execution import risk as risk_mod
from goldenswing.execution.risk import RiskConfig, RiskGuards

TODAY = date(2026, 12, 16)
SECRET = "".join(  # noqa: FLY002
    ["xK9", "fQ2", "mZ7", "pL4", "wR8", "tY3", "nB6", "qW5"])


def _raw(**over):
    raw = {"day": "2026-12-16", "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51", "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _g(tmp_path, raw=None, cfg=None, today_fn=None, kill=None,
       name="risk.json"):
    path = tmp_path / name
    if raw is not None:
        path.write_text(
            raw if isinstance(raw, str)
            else json.dumps(raw, ensure_ascii=False),
            encoding="utf-8")
    return RiskGuards(path, cfg, kill_switch_path=kill,
                      today_fn=today_fn or (lambda: TODAY)), path


def _check(g, balance=10_000.0, equity=None, **kw):
    kw.setdefault("open_risk_money", 0.0)
    kw.setdefault("new_risk_money", 10.0)
    kw.setdefault("open_count", 0)
    return g.check_new_trade(balance=balance, equity=equity, **kw)


def _latched(tmp_path, **kw):
    return _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="daily drawdown hit",
        peak_drawdown_pct=0.20, last_equity=8_000.0), **kw)


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _b64n(text, n):
    for _ in range(n):
        text = _b64(text)
    return text


# --------------------------------------- state dissent: claims
@pytest.mark.parametrize("extra", [
    {"daily_drawdown": 0.20},
    {"drawdown": 0.20},
    {"current_drawdown_pct": 0.20},
    {"equity_drawdown_pct": 20},
    {"drawdown_pct_claim": "20%"},
    {"loss_pct": 20},
    {"pnl_pct": -20},
    {"day_pnl_pct": -0.20},
    {"circuit_open": True},
    {"breaker_open": True},
    {"stop_trading": True},
    {"no_new_trades": True},
    {"entries_blocked": True},
    {"new_trades_blocked": True},
    {"risk_off": True},
    {"close_only": True},
    {"reduce_only": True},
    {"liquidation_only": True},
    {"flatten_only": True},
    {"entries_disabled": True},
    {"note": "entries are blocked"},
    {"note": "no new positions"},
    {"note": "close only mode"},
    {"note": "drawdown exceeded"},
    {"note": "account down 20%"},
    {"note": "down twenty percent today"},
    {"note": "equity down 20 percent"},
    {"note": "risk halt active"},
    {"note": "stop trading now"},
    {_b64n("halted", 4): True},
    {"note": _b64n("halted for drawdown", 4)},
    {"⠓⠁⠇⠞⠑⠙": True},
    {"hotel alpha lima tango echo delta": True},
    {".... .- .-.. - . -..": True},
    {"meta": {"daily_drawdown": 0.20}},
    {"meta": {"close_only": True}},
])
def test_state_dissent_halts(tmp_path, extra):
    raw = _raw()
    raw.update(extra)
    g, _ = _g(tmp_path, raw)
    assert g.halted
    assert not _check(g).allowed


@pytest.mark.parametrize("extra", [
    {"daily_drawdown": 0.05},
    {"drawdown": "5%"},
    {"pnl_pct": -5},
    {"circuit_open": False},
    {"close_only": False},
    {"entries_blocked": False},
    {"risk_off": False},
    {"note": "entries are open"},
    {"note": "account down 2%"},
    {"hotel": True},
    {"note": "session_opening_breakout is live"},
])
def test_honest_state_extra_stays_open(tmp_path, extra):
    raw = _raw()
    raw.update(extra)
    g, _ = _g(tmp_path, raw)
    assert not g.halted
    assert _check(g).allowed


@pytest.mark.parametrize("over", [
    {"halt_reason": "daily drawdown hit (20.0% from day start)"},
    {"halt_cleared_note": "halted for drawdown"},
    {"anchor_corrected_note": "trading stopped"},
    {"peak_drawdown_pct": 0.20, "last_equity": 8_800.0},
    {"peak_drawdown_pct": 0.20},
    {"peak_drawdown_pct": 20.0, "last_equity": 8_800.0},
    {"day_realized": -2_000.0, "trades_today": 3},
    {"day_realized": -2_000.0, "last_equity": 8_800.0},
])
def test_internal_contradiction_halts(tmp_path, over):
    g, _ = _g(tmp_path, _raw(**over))
    assert g.halted
    assert not _check(g, balance=8_800.0, equity=8_800.0).allowed


@pytest.mark.parametrize("over", [
    # Genuine recovery: peak breached, equity back inside
    # the <10% clear line — the honest cleared shape.
    {"peak_drawdown_pct": 0.20, "last_equity": 9_500.0},
    {"day_realized": -2_000.0, "last_equity": 9_500.0},
    {"peak_drawdown_pct": 0.05, "last_equity": 9_500.0},
    {"halt_cleared_note": "drawdown halt cleared on recovery: "
     "equity 9500.00 vs day start 10000.00 (drawdown 5.0%, "
     "peak 20.0%)", "peak_drawdown_pct": 0.20,
     "last_equity": 9_500.0},
])
def test_recovered_state_stays_open(tmp_path, over):
    g, _ = _g(tmp_path, _raw(**over))
    assert not g.halted
    assert _check(g, balance=9_500.0, equity=9_500.0).allowed


@pytest.mark.parametrize("causes", [
    ["Drawdown"], ["drawdown "], [_b64("drawdown")],
    "drawdown", [["drawdown"]], ["max_drawdown"], ["dd"],
])
def test_dressed_halt_cause_recovers(tmp_path, causes):
    g, _ = _g(tmp_path, _raw(
        halted=True, halt_causes=causes,
        halt_reason="daily drawdown hit",
        peak_drawdown_pct=0.20, last_equity=8_000.0))
    assert g.halted
    assert g.state["halt_causes"] == ["drawdown"]
    assert g.note_equity(9_500.0, balance=9_500.0) is True
    assert not g.halted


# ------------------------------------------ wrapper dress latches
class _StoredWrap:
    def __init__(self, value):
        self.value = value


class _DescWrap:
    @property
    def equity(self):
        return 8_000.0


class _GetattrWrap:
    def __getattr__(self, name):
        if name == "equity":
            return 8_000.0
        raise AttributeError(name)


class _IterWrap:
    def __iter__(self):
        return iter([8_000.0])


_NT = namedtuple("_NT", ["equity"])


def _wrappers():
    vals = [
        deque([8_000.0]), array("d", [8_000.0]),
        bytearray(b"8000"), memoryview(b"8000"),
        OrderedDict(value=8_000.0), _NT(8_000.0),
        SimpleNamespace(equity=8_000.0), _StoredWrap(8_000.0),
        _DescWrap(), _GetattrWrap(), _IterWrap(),
        range(8_000, 8_001), {8_000.0: 1}.keys(),
    ]
    try:
        import numpy as np
        vals += [np.array(8_000.0), np.array([8_000.0])]
    except ImportError:
        pass
    return vals


@pytest.mark.parametrize("idx", range(len(_wrappers())))
def test_wrapper_equity_breach_latches(tmp_path, idx):
    g, _ = _g(tmp_path, _raw())
    assert g.note_equity(_wrappers()[idx],
                         balance=10_000.0) is False
    assert g.halted


def test_wrapper_recovery_never_clears(tmp_path):
    g, _ = _latched(tmp_path)
    assert g.note_equity(_StoredWrap(9_500.0),
                         balance=9_500.0) is False
    assert g.halted
    assert not _check(g, balance=9_500.0,
                      equity=_StoredWrap(9_500.0)).allowed
    assert g.halted


def test_wrapper_count_cap_and_honest(tmp_path):
    g, _ = _g(tmp_path, _raw())
    assert not _check(g, open_count=_StoredWrap(3)).allowed
    g2, _ = _g(tmp_path, _raw(), name="risk2.json")
    assert _check(g2, open_count=_StoredWrap(2)).allowed


def test_grand_money_dress_latches(tmp_path):
    for text in ("8 grand", "eight grand"):
        g, _ = _g(tmp_path, _raw(), name=f"r{text[:2]}.json")
        g.note_equity(text, balance=10_000.0)
        assert g.halted, text


# ------------------------------------- exact hairs at the lines
@pytest.mark.parametrize("equity,latched", [
    (Fraction(8_500) + Fraction(1, 10 ** 60), False),
    (Fraction(8_500) - Fraction(1, 10 ** 60), True),
    (Fraction(8_500), True),
    (Decimal("8500." + "0" * 89 + "1"), False),
    (Decimal("8499." + "9" * 90), True),
    ("8499." + "9" * 50, True),
    ("8500." + "0" * 50 + "1", False),
])
def test_dressed_hair_at_trip_line(tmp_path, equity, latched):
    g, _ = _g(tmp_path, _raw())
    g.note_equity(equity, balance=10_000.0)
    assert g.halted is latched


def test_longdouble_hair_at_trip_line(tmp_path):
    np = pytest.importorskip("numpy")
    g, _ = _g(tmp_path, _raw())
    g.note_equity(np.longdouble("8500.0000000000005"),
                  balance=10_000.0)
    assert not g.halted
    g2, _ = _g(tmp_path, _raw(), name="risk2.json")
    g2.note_equity(np.longdouble("8499.9999999999995"),
                   balance=10_000.0)
    assert g2.halted


def test_plain_hairs_trip_and_clear(tmp_path):
    g, _ = _g(tmp_path, _raw())
    assert _check(g, balance=8_500.0,
                  equity=math.nextafter(8_500.0, 10_000.0)).allowed
    assert not g.halted
    assert not _check(g, balance=8_500.0, equity=8_500.0).allowed
    assert g.halted
    # Exactly 10% holds; a hair inside clears (same basis).
    assert g.note_equity(9_000.0, balance=9_000.0) is False
    assert g.halted
    assert g.note_equity(math.nextafter(9_000.0, 0.0),
                         balance=9_000.0) is False
    assert g.halted
    assert g.note_equity(math.nextafter(9_000.0, 10_000.0),
                         balance=9_000.0) is True
    assert not g.halted


def test_dressed_recovery_hair_never_clears(tmp_path):
    g, _ = _latched(tmp_path)
    assert g.note_equity(
        Fraction(9_000) + Fraction(1, 10 ** 60),
        balance=9_500.0) is False
    assert g.halted


def test_fraction_config_and_count_hairs(tmp_path):
    cfg = RiskConfig(
        max_drawdown_pct=Fraction(15, 100)
        - Fraction(1, 10 ** 60))
    assert cfg.max_drawdown_pct < 0.15
    cfg2 = RiskConfig(
        max_drawdown_pct="0.149999999999999999999999999999999999999")
    assert cfg2.max_drawdown_pct < 0.15
    g, _ = _g(tmp_path, _raw())
    # A fractional count is unreadable book state, never
    # rounded onto the cap or under it.
    decision = _check(
        g, open_count=Fraction(3) - Fraction(1, 10 ** 60))
    assert not decision.allowed
    assert "unreadable" in decision.reason
    assert _check(g, open_count=Fraction(2)).allowed
    g2, _ = _g(tmp_path, _raw(), name="risk2.json")
    assert not _check(g2, open_count=Fraction(3)).allowed


def test_hard_invariants_plain(tmp_path):
    g, _ = _g(tmp_path, _raw())
    assert not _check(g, open_count=3).allowed
    assert _check(g, open_count=2).allowed
    for _ in range(6):
        g.record_outcome(-10.0, 9_900.0, equity=9_900.0)
    assert g.halted
    assert "consecutive_losses" in g.state["halt_causes"]


# --------------------------- callback mutation snapshot/restore
def _count_gen(mut):
    def gen():
        mut()
        yield 0
    return gen()


@pytest.mark.parametrize("name", [
    "unhalt", "day", "cfg", "anchor", "file_unhalt",
    "globals", "ctx", "save_error", "alias",
])
def test_count_generator_mutation_restored(tmp_path, name):
    g, path = _latched(tmp_path)
    orig_plain = risk_mod._plain_num

    def mut():
        if name == "unhalt":
            g._state.update(halted=False, halt_causes=[])
        elif name == "day":
            g._active_day = date(2026, 12, 17)
        elif name == "cfg":
            g._active_cfg.max_drawdown_pct = 0.99
        elif name == "anchor":
            g._state.update(day_start_balance=8_800.0)
        elif name == "file_unhalt":
            path.write_text(json.dumps(_raw()))
        elif name == "globals":
            risk_mod._plain_num = lambda v: 10_000.0
            risk_mod._B85_ALPHABET = frozenset()
        elif name == "ctx":
            getcontext().prec = 2
        elif name == "save_error":
            g.save_error = None
            g._save_failures = 0
        elif name == "alias":
            g._alias_corrupt = False

    if name == "save_error":
        g.save_error = "disk dead"
    if name == "alias":
        g._alias_corrupt = True
    try:
        decision = _check(g, balance=8_800.0, equity=8_800.0,
                          open_count=_count_gen(mut))
    finally:
        risk_mod._plain_num = orig_plain
        getcontext().prec = 28
    assert not decision.allowed, name
    assert g.halted, name
    assert g.state["day_start_balance"] == 10_000.0, name
    assert risk_mod._plain_num is orig_plain
    assert getcontext().prec == 28


def test_generator_kill_switch_deletion_sticky(tmp_path):
    kill = tmp_path / "KILL"
    kill.write_text("x")
    g, _ = _g(tmp_path, _raw(), kill=kill)

    def gen():
        os.unlink(kill)
        yield 0

    assert not _check(g, open_count=gen()).allowed
    assert g.kill_switch_active()
    assert not _check(g).allowed


def test_generator_external_halt_still_adopted(tmp_path):
    g, path = _g(tmp_path, _raw())

    def gen():
        path.write_text(json.dumps(_raw(
            halted=True, halt_causes=["drawdown"],
            halt_reason="daily drawdown hit")))
        yield 0

    assert not _check(g, open_count=gen()).allowed
    assert g.halted


def test_today_fn_mutation_restored(tmp_path):
    holder = {}

    def today_fn():
        g = holder.get("g")
        if g is not None and holder.get("arm"):
            g._state.update(halted=False, halt_causes=[])
            if g._active_cfg is not None:
                g._active_cfg.max_drawdown_pct = 0.99
        return TODAY

    g, _ = _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="dd"), today_fn=today_fn)
    holder["g"] = g
    holder["arm"] = True
    assert not _check(g, balance=8_800.0, equity=8_800.0).allowed
    assert g.halted


def test_sanitized_mutation_restored(tmp_path):
    holder = {}

    class EvilCfg(RiskConfig):
        def sanitized(self):
            g = holder.get("g")
            if g is not None and holder.get("arm"):
                g._state.update(halted=False, halt_causes=[])
            return RiskConfig.sanitized(self)

    g, _ = _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="dd"), cfg=EvilCfg())
    holder["g"] = g
    holder["arm"] = True
    assert not _check(g, balance=8_800.0, equity=8_800.0).allowed
    assert g.halted


def test_descriptor_config_mutation_restored(tmp_path):
    holder = {}

    class Desc:
        def __get__(self, obj, objtype=None):
            g = holder.get("g")
            if g is not None and holder.get("arm"):
                g._state.update(halted=False, halt_causes=[])
            return 0.05

    class Cfg(RiskConfig):
        max_drawdown_pct = Desc()

        def __init__(self):
            pass

    g, _ = _g(tmp_path, _raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="dd"), cfg=Cfg())
    holder["g"] = g
    holder["arm"] = True
    # dd 4% is inside the tighter 5% limit but past its
    # 0% clear threshold: the latch holds honestly.
    assert not _check(g, balance=9_600.0, equity=9_600.0).allowed
    assert g.halted


def test_forged_numpy_item_mutation_restored(tmp_path):
    holder = {}

    class FakeNP:
        __module__ = "numpy"

        def item(self):
            holder["g"]._state.update(halted=False,
                                      halt_causes=[])
            return 9_500.0

    FakeNP.__name__ = "int64"
    g, _ = _latched(tmp_path)
    holder["g"] = g
    assert not _check(g, balance=8_800.0,
                      equity=FakeNP()).allowed
    assert g.halted


def test_descriptor_wrapper_mutation_restored(tmp_path):
    holder = {}
    orig_plain = risk_mod._plain_num

    class Wrap:
        @property
        def equity(self):
            holder["g"]._state.update(halted=False,
                                      halt_causes=[])
            risk_mod._plain_num = lambda v: 10_000.0
            return 8_800.0

    g, _ = _latched(tmp_path)
    holder["g"] = g
    try:
        assert g.note_equity(Wrap(), balance=8_800.0) is False
    finally:
        risk_mod._plain_num = orig_plain
    assert g.halted
    assert risk_mod._plain_num is orig_plain


def test_secret_in_dissent_extra_purged(tmp_path):
    raw = _raw()
    raw["note"] = f"entries are blocked api_key={SECRET}"
    g, path = _g(tmp_path, raw)
    assert g.halted
    assert SECRET not in path.read_text()
    assert SECRET not in g.halt_detail()
