"""Playbooks round14 slice B: base/common construction.

Failing-first on base c2db13d, NEXT shapes beyond round13:
foreign-splice bars inside the 0.5-2x whole-bar band minting
hundreds of R in simulate_exit (1.5x/0.55x gap, fill outside
the traded range, hair risk booking ~1000R), candidate/setup
dissent beside exact geometry (respelled e-entry twin at top
level, dir/direction2, unbound score/atr/index/timestamp,
JSON/assignment/encoded geometry text, encoded secret dress,
outcome side/sl/tp twins), generator context
vanishing instead of poisoning, callback rebinding of the
base/common gate helpers themselves (Candidate, _filter_emitted,
_sound_verdict, common._plain_num/_float_array) persisting
past the seam, evil-tz signal stamps, and hair geometry in
signal/verdict/trigger/floor repair.  Honest setups, honest
gap fills and all 139 registry names survive.
"""
import datetime
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from goldenswing.backtest.harness import Outcome
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import base as B
from goldenswing.playbooks import common as C

IDX = pd.date_range("2026-01-05", periods=60, freq="h", tz="UTC")


def _frame():
    return pd.DataFrame(
        {"time": IDX, "open": 4000.0, "high": 4002.0,
         "low": 3998.0, "close": 4000.0, "volume": 100.0},
        index=IDX)


def _sig(**kw):
    sig = GoldenSignal(
        index=59, timestamp=IDX[59], direction=1, score=70.0,
        kind="k", factors=["honest"], entry_zone=(4000.0, 4000.0),
        entry_ref=4000.0, invalidation=3995.0,
        targets=[4010.0], atr=5.0)
    for k, v in kw.items():
        setattr(sig, k, v)
    return sig


_DEFAULT_CTX = object()


def _cand(context=_DEFAULT_CTX, outcome=None, thesis="thesis"):
    out = outcome or Outcome(
        signal=_sig(), entry_index=59, exit_index=59,
        r_net=1.5, hold_bars=0, exit_reason="target")
    return B.Candidate(
        "pb14b", out, 70.0, thesis,
        {"direction": 1, "entry": 4000.0, "stop": 3995.0,
         "target": 4010.0} if context is _DEFAULT_CTX
        else context)


def _sound(context=_DEFAULT_CTX, **kw):
    return B._sound_candidate(_cand(context, **kw), "pb14b", 60)


def _sim(bar=None, **kw):
    n = 60
    o = np.full(n, 4000.0)
    h, low, c = o + 2, o - 2, o.copy()
    if bar is not None:
        o[11], h[11], low[11], c[11] = bar
    args = {"direction": 1, "entry": 4000.0, "stop": 3995.0,
            "invalidation": 3995.0, "target": 4010.0}
    args.update(kw)
    return C.simulate_exit(
        args["direction"], args["entry"], args["stop"],
        args["invalidation"], args["target"], o, h, low, c, 10)


# --------------------------------------- simulate_exit splice/hair
def test_simulate_exit_foreign_splice_and_hair_book_no_r():
    # Inside the round13 0.5-2x band, a one-bar splice to a
    # foreign scale still minted +/- hundreds of R.
    for bar in ((6000.0, 6002.0, 5998.0, 6000.0),
                (4800.0, 4802.0, 4798.0, 4800.0),
                (2200.0, 2202.0, 2198.0, 2200.0),
                (2040.0, 2042.0, 2038.0, 2040.0),
                # Fill outside the traded range: open/close
                # beyond high/low is not a fill that traded.
                (7000.0, 4011.0, 3998.0, 4000.0),
                (2100.0, 4002.0, 3994.0, 4000.0),
                (4000.0, 4002.0, 3998.0, 2100.0)):
        assert _sim(bar) is None, bar
    assert _sim((4000.0, 4002.0, 3998.0, 7900.0),
                direction=-1, stop=4005.0,
                invalidation=4005.0, target=3990.0) is None
    # Hair risk/target geometry books R no trade produced.
    assert _sim((4000.0, 4011.0, 3999.995, 4005.0),
                stop=3999.99, invalidation=3999.99) is None
    assert _sim((4000.0, 4011.0, 3999.95, 4005.0),
                stop=3999.9, invalidation=3999.9) is None
    assert _sim((4000.0, 4000.02, 3999.0, 4000.01),
                target=4000.01) is None
    # Decimal/Fraction dress stays refused (exact types only).
    assert _sim(entry=Decimal(4000)) is None
    assert _sim(stop=Fraction(7999, 2)) is None
    # Honest target, honest gap-through-stop at gold scale,
    # and the pinned prev-close-stamped gap bar still book.
    out = _sim((4000.0, 4011.0, 3998.0, 4010.0))
    assert out is not None and out[2] == "target" and out[0] > 1.4
    out = _sim((3980.0, 3982.0, 3978.0, 3980.0))
    assert out is not None and out[2] == "stop" and out[0] < -3.9
    o = np.array([101.0, 101.0])
    h = np.array([101.5, 106.0])
    low = np.array([100.6, 104.0])
    c = np.array([101.0, 105.5])
    out = C.simulate_exit(1, 100.8, 100.2, 100.5, 105.46,
                          o, h, low, c, 0)
    assert out is not None and out[2] == "target"


def test_floor_aware_hair_atr_and_generator_levels():
    h = np.full(100, 4002.0)
    low = np.full(100, 3998.0)
    # Hair ATR: a 0.0005 invalidation is not structural.
    assert C.floor_aware_invalidation(
        h, low, 4000.0, 1, 0.001, 50,
        extra_levels=[3999.9995]) is None
    # A generator of declared levels is exhausted/ignored
    # dress, never a silent fall-through to swing levels.
    assert C.floor_aware_invalidation(
        h, low, 4000.0, 1, 5.0, 50,
        extra_levels=(x for x in [3997.5])) is None
    assert C.floor_aware_invalidation(
        h, low, 4000.0, 1, 5.0, 50,
        extra_levels=[3997.5]) == 3997.5
    assert C.floor_aware_invalidation(
        h, low, Decimal(4000), 1, 5.0, 50,
        extra_levels=[3997.5]) is None


# ------------------------------------------- candidate dissent
def test_candidate_context_dissent_beside_exact_geometry():
    assert _sound() is True
    base = {"direction": 1, "entry": 4000.0, "stop": 3995.0,
            "target": 4010.0}
    for extra in (
            {"\u0435ntry": 10.0},          # Cyrillic-e entry twin
            {"entr\u0443": 10.0},          # Cyrillic-u entry twin
            {"directi\u2c9fn": -1},        # Coptic-o direction
            {"dir": -1},
            {"direction2": -1},
            {"score": 999.0},
            {"score": Decimal(70)},
            {"atr": 999.0},
            {"atr": 0.0001},
            {"index": 9999},
            {"bar_index": 9999},
            {"timestamp": "2099-01-01"},
            {"timestamp": pd.Timestamp("2099-01-01", tz="UTC")},
            {"meta": {"score": 999.0}},
            {"meta": {"index": 9999}},
            {"note": '{"direction": -1}'},
            {"note": '{"entry": 10, "stop": 9999}'},
            {"note": "direction=-1 entry=10 stop=9999"},
            {"note": "eyJkaXJlY3Rpb24iOiAtMX0="},
            {"note": "\\u0064irection=-1"},
            {"note": "seed%20phrase alpha bravo"},
            {"note": "SEEDPHRASE alpha bravo"},
            {"note": "s e e d phrase alpha bravo"},
            {"note": "7365656420706872617365"},
    ):
        assert _sound({**base, **extra}) is False, extra
    # Honest bound facts and honest prose survive.
    for extra in (
            {"score": 70.0, "atr": 5.0, "index": 59,
             "bar_index": 40, "timestamp": str(IDX[59])},
            {"score": None, "atr": 0.0},
            {"note": "pin bar rejection at london open"},
            {"note": "seed of the move was asia sweep"},
            {"bias": -1, "note": "countertrend bias on h4"},
            {"dir": 1},
    ):
        assert _sound({**base, **extra}) is True, extra
    # Duplicate-key JSON two-trades text in thesis/factors.
    assert _sound(thesis='{"direction":-1,"direction":1}') is False
    assert B._sound_signal(
        _sig(factors=['{"direction":-1}']), 59) is False
    assert B._sound_signal(
        _sig(factors=["seed%20phrase alpha"]), 59) is False


def test_candidate_outcome_twins_and_r_cap():
    for attr, value in (
            ("side", -1), ("dir", -1), ("direction2", -1),
            ("sl", 10.0), ("tp", 1.0), ("entry", 10.0),
            ("stop", 10.0), ("target", 1.0), ("score", 999.0),
            ("atr", 999.0), ("index", 9999),
            ("timestamp", "2099-01-01")):
        out = Outcome(signal=_sig(), entry_index=59,
                      exit_index=59, r_net=1.5, hold_bars=0,
                      exit_reason="target")
        setattr(out, attr, value)
        assert _sound(outcome=out) is False, attr
    out = Outcome(signal=_sig(), entry_index=59, exit_index=59,
                  r_net=9999.0, hold_bars=0, exit_reason="target")
    assert _sound(outcome=out) is False
    out = Outcome(signal=_sig(), entry_index=59, exit_index=59,
                  r_net=2.5, hold_bars=0, exit_reason="target")
    out.side = 1
    assert _sound(outcome=out) is True


def test_candidate_non_dict_context_poisons():
    def gen():
        yield ("direction", -1)

    cand = _cand(context=gen())
    assert cand.context == {"direction": 0}
    assert B._sound_candidate(cand, "pb14b", 60) is False
    assert _sound({}) is True


# ------------------------------------- hair geometry / evil tz
class _EvilTZ(datetime.tzinfo):
    n = 0

    def utcoffset(self, dt):
        _EvilTZ.n += 1
        return datetime.timedelta(
            hours=14 if _EvilTZ.n % 2 else -12)

    def tzname(self, dt):
        return "EVIL"

    def dst(self, dt):
        return datetime.timedelta(0)


def test_hair_geometry_and_evil_tz_signal_verdict_trigger():
    assert B._sound_signal(_sig(), 59) is True
    assert B._sound_signal(_sig(invalidation=3999.99), 59) is False
    assert B._sound_signal(_sig(targets=[4000.01]), 59) is False
    assert B._sound_signal(_sig(atr=0.0001), 59) is False
    evil = datetime.datetime(2026, 1, 7, 12, tzinfo=_EvilTZ())
    assert B._sound_signal(_sig(timestamp=evil), 59) is False
    verdict = B.PlaybookVerdict(
        playbook="pb14b", status="valid", direction=1,
        score=70.0, invalidation=3999.99, costs=0.0,
        entry=4000.0, stop=3999.99, target=4000.01,
        pattern="p", reason="ok",
        trigger_context={"direction": 1, "entry": 4000.0})
    assert B._sound_verdict(verdict, "pb14b", 1) is False
    honest = B.PlaybookVerdict(
        playbook="pb14b", status="valid", direction=1,
        score=70.0, invalidation=3995.0, costs=0.0,
        entry=4000.0, stop=3995.0, target=4010.0,
        pattern="p", reason="ok",
        trigger_context={"direction": 1, "entry": 4000.0,
                         "stop": 3995.0, "target": 4010.0})
    assert B._sound_verdict(honest, "pb14b", 1) is True
    snap = B.snapshot_trigger_context(
        {"direction": 1, "entry": 4000.0, "stop": 3999.99,
         "target": 4000.01})
    assert "stop" not in snap and "target" not in snap
    snap = B.snapshot_trigger_context(
        {"direction": 1, "entry": 4000.0, "stop": 3995.0,
         "target": 4010.0})
    assert snap["stop"] == 3995.0 and snap["target"] == 4010.0


# ------------------------------------------ callback rebinding
def test_callback_rebinding_gate_helpers_restored():
    ctx = B.EngineContext(df=_frame(), states=[], years=1.0,
                          instrument="XAUUSD")
    pre = _cand()

    def make(mut):
        class Pb(B.Playbook):
            name = "pb14b"
            live = True

            def candidates(self, ctx):
                mut()
                return [pre]
        return Pb()

    cases = [
        (B, "Candidate", object),
        (B, "_filter_emitted", lambda *a, **k: [pre]),
        (B, "_CONTROL_RE", __import__("re").compile("(?!)")),
        (B, "clean_text", lambda *a, **k: True),
        (C, "_plain_num", lambda v: 4000.0),
        (C, "_float_array",
         lambda v: np.full(60, 4011.0)),
        (C, "_scale_ok", lambda *a: True),
    ]
    for module, attr, fake in cases:
        original = getattr(module, attr)
        try:
            out = make(
                lambda m=module, a=attr, f=fake:
                setattr(m, a, f)).candidates(ctx)
            assert out == [], (module.__name__, attr)
            assert getattr(module, attr) is original, attr
        finally:
            setattr(module, attr, original)
    # Honest scan still emits after the poison attempts.
    assert len(make(lambda: None).candidates(ctx)) == 1


def test_evaluate_callback_rebinding_sound_verdict():
    original = B._sound_verdict

    class Pb(B.Playbook):
        name = "pb14b"
        live = True

        def candidates(self, ctx):
            return []

        def evaluate(self, bars, ctx):
            B._sound_verdict = lambda *a: True
            return B.PlaybookVerdict(
                playbook="pb14b", status="valid", direction=-1,
                score=999.0, invalidation=10.0, costs=0.0,
                entry=10.0, stop=9999.0, target=1.0,
                pattern="p", reason="ok",
                trigger_context={"direction": 1})
    try:
        verdicts = B.evaluate_all_playbooks(
            [Pb()], _frame(), {"direction": 1})
        assert verdicts[0].status == "invalid"
        assert B._sound_verdict is original
    finally:
        B._sound_verdict = original


# ------------------------------------------------ honest / 139
def test_honest_registry_139_names_survive():
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in ("rbs_ha_hier", "left_shoulder_h4_m1",
                 "fresh_level_h4",
                 "left_shoulder_retest_counter_m1"):
        assert name in EXECUTE_PLAYBOOK_NAMES
