"""Playbooks round8 slice C: individual-family degenerate audit.

Reproduced on base 3a6f16d before the fix:

- strict_band_ok TOCTOU: it called live_band_ok(signal) (which
  snapshots) and then RE-READ kind/direction/entry/invalidation/
  atr/targets/index off the live object.  An atr getter answering
  3000 for the sanity+band snapshots and 5.0 for the strict read
  verified an entry 150 points (30 honest ATR) from the signal
  bar — every strict_band family inherited the flip.
- QM family check_live_signal (qm_m5/m15/d1/m15_daily and
  levels_qm by inheritance) never layered the owner band and
  never bound its facts to the signal: entry 500 points from the
  bar, facts describing a different trade than the entry,
  epsilon risk with a forged epsilon ATR, a wrong kind and a
  direction flipping after signal_sane all verified.
- levels_h4_sup_buy layered only live_band_ok (no strict scale
  band: atr 3000 made entry/risk vacuous) behind getattr
  kind/direction pre-reads an evil __eq__ / flipping getter
  walked through.
- fvg_midline restored pending had no relation to the cursor:
  a setup_index in the future filled on the next bar, ancient
  and duplicate setups lingered, atr 1e6 restored verbatim.
  trendline_retest restored pending likewise: future break_bar,
  duplicate breaks (two signals one retest), away=999 arming
  after a single away bar.
- Restore cursors coerced: int("99")/int(99.9)/int(True) in
  turtle/inversion/order_block/retracement/v_reversal (junk
  raised, so the base wrapper reset the whole machine, sane
  engine included), _int_or in killzone/judas, float cursor in
  auction, int() in trend_momentum/trendline, negative cursor
  in session_range, unbounded cursor (dead-live) everywhere.
- CoW rehearsal (owner live box died 'assignment destination
  is read-only' under pandas Copy-on-Write): scope families'
  live+candidates paths on read-only arrays with CoW on and
  NaN/inf/negative bars — no crash, no caller mutation.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import goldenswing.playbooks as P
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.macd_momentum import MacdMomentumPlaybook
from goldenswing.playbooks.sweep_reversal import strict_band_ok
from goldenswing.reader.reader import MarketReader


def _frame(n=300, seed=7, freq="1h"):
    rng = np.random.default_rng(seed)
    base = 3700 + np.cumsum(rng.normal(0.8, 3, n))
    o = np.roll(base, 1)
    o[0] = base[0]
    sp = np.abs(rng.normal(3, 1, n))
    idx = pd.date_range("2026-10-01", periods=n, freq=freq,
                        tz="UTC")
    return pd.DataFrame(
        {"open": o, "high": np.maximum(o, base) + sp,
         "low": np.minimum(o, base) - sp, "close": base,
         "tick_volume": 100.0, "volume": 100.0}, index=idx)


FR = _frame()
C = float(FR.close.iloc[100])
CTX = EngineContext(df=FR, states=[], years=1.0,
                    instrument="XAUUSD")


class _Sig:
    direction = 1
    index = 100
    broker_stop = 0.0
    score = 80.0

    def __init__(self, entry, atr=5.0, kind="sweep"):
        self.entry_ref = entry
        self.invalidation = entry - 10.0
        self.targets = [entry + 30.0]
        self.kind = kind
        self.atr = atr
        self.timestamp = FR.index[100]


# ------------------------------------------- strict_band TOCTOU

class _FlipAtr(_Sig):
    """atr 3000 for the sanity+band snapshot reads, then 5.0."""

    def __init__(self):
        super().__init__(C + 150)
        self._n = 0

    @property
    def atr(self):
        self._n += 1
        return 3000.0 if self._n <= 4 else 5.0

    @atr.setter
    def atr(self, value):
        pass


def test_strict_band_atr_flip_refused():
    honest = _Sig(C + 150, atr=5.0)
    assert not strict_band_ok(honest, CTX)[0]
    assert not strict_band_ok(_FlipAtr(), CTX)[0]
    pb = P.SweepReversalPlaybook()
    assert not pb.check_live_signal(_FlipAtr(), CTX)[0]
    # Honest near signal still verifies through the same gate.
    assert pb.check_live_signal(_Sig(C), CTX)[0]


# ------------------------------------------------ QM live gate

def _qm_sig(entry=C, atr=5.0, kind="qm_m5", qm=None, head=None,
            neck=None, risk=5.0, target=None):
    sig = _Sig(entry, atr=atr, kind=kind)
    sig.invalidation = entry - risk
    sig.targets = [target if target is not None else entry + 15]
    sig.score = 60.0
    sig.live_context = {
        "touch_index": 100,
        "qm_level": entry if qm is None else qm,
        "head": entry - 3.75 if head is None else head,
        "neckline": entry + 15 if neck is None else neck,
        "break_index": 90, "direction": 1,
        "p0_index": 70, "p1_index": 80, "p2_index": 85}
    return sig


def test_qm_honest_verifies():
    assert P.QMM5Playbook().check_live_signal(_qm_sig(), CTX)[0]


@pytest.mark.parametrize("sig", [
    _qm_sig(entry=C + 500),                      # entry far away
    _qm_sig(entry=C + 500, qm=C, head=C - 3.75,  # facts != entry
            neck=C + 15),
    _qm_sig(atr=0.001, risk=0.001, target=C + 0.01,
            head=C - 0.002, neck=C + 0.01),      # epsilon geometry
    _qm_sig(atr=3000.0, risk=3000.0),            # forged ATR scale
    _qm_sig(kind="qm_m15"),                      # another clock
    _qm_sig(head=C - 100.0),                     # stop != head-buffer
    _qm_sig(neck=C + 90.0),                      # target != neckline
    _qm_sig(qm=C + 3.0),                         # entry != QM level
])
def test_qm_forged_refused(sig):
    assert not P.QMM5Playbook().check_live_signal(sig, CTX)[0]


def test_qm_direction_flip_refused():
    class Flip(_Sig):
        def __init__(self):
            super().__init__(C, kind="qm_m5")
            self.invalidation = C - 5.0
            self.targets = [C + 15]
            self.score = 60.0
            self._n = 0
            self.live_context = _qm_sig().live_context

        @property
        def direction(self):
            self._n += 1
            return 1 if self._n <= 1 else -1

    assert not P.QMM5Playbook().check_live_signal(Flip(), CTX)[0]


def test_levels_qm_inherits_band():
    sig = _qm_sig(entry=C + 500, kind="levels_qm")
    sig.live_context.update(
        h4_level=C + 500, h4_level_dist_atr=0.0, h4_atr=5.0)
    assert not P.LevelsQMPlaybook().check_live_signal(sig, CTX)[0]
    honest = _qm_sig(kind="levels_qm")
    honest.live_context.update(
        h4_level=C, h4_level_dist_atr=0.0, h4_atr=5.0)
    assert P.LevelsQMPlaybook().check_live_signal(honest, CTX)[0]


# --------------------------------------------------- levels_h4

def test_levels_h4_scale_and_flip_refused():
    pb = P.LevelsH4SupBuyPlaybook()
    honest = _Sig(C, kind="levels_h4_sup_buy")
    honest.score = 60.0
    assert pb.check_live_signal(honest, CTX)[0]
    forged_atr = _Sig(C + 150, atr=3000.0,
                      kind="levels_h4_sup_buy")
    forged_atr.invalidation = C + 140
    forged_atr.score = 60.0
    assert not pb.check_live_signal(forged_atr, CTX)[0]

    class EvilStr(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    evil = _Sig(C, kind="levels_h4_sup_buy")
    evil.kind = EvilStr("something_else")
    evil.score = 60.0
    assert not pb.check_live_signal(evil, CTX)[0]
    short = _Sig(C, kind="levels_h4_sup_buy")
    short.direction = -1
    short.invalidation = C + 10
    short.targets = [C - 30]
    short.score = 60.0
    assert not pb.check_live_signal(short, CTX)[0]


# ---------------------------------------------- fvg_midline restore

_SETUP = {"index": 95, "direction": 1, "mid": C - 1,
          "stop": C - 6, "risk": 5.0, "atr": 5.0,
          "fvg_top": C + 1, "fvg_bottom": C - 3,
          "fvg_created_at": 90, "choch_index": 92,
          "choch_level": C + 2}


def test_fvg_midline_restored_pending_cursor_bound():
    pb = P.FVGMidlinePlaybook()
    pb.import_state({"processed": 99, "pending": [dict(_SETUP)]})
    assert len(pb.export_state()["pending"]) == 1
    forged = [
        dict(_SETUP, index=5000),            # future setup
        dict(_SETUP, index=10, fvg_created_at=5,
             choch_index=8),                 # ancient, expired
        dict(_SETUP, atr=1e6),               # ATR off scale
        dict(_SETUP, atr=0.001),             # risk/atr off band
        dict(_SETUP),                        # duplicate twin
    ]
    pb = P.FVGMidlinePlaybook()
    pb.import_state({"processed": 99,
                     "pending": [dict(_SETUP)] + forged})
    assert len(pb.export_state()["pending"]) == 1


# ------------------------------------------- trendline restore

_PENDING = {"slope": 0.01, "a1i": 80, "a1p": C, "d_trade": 1,
            "break_bar": 95, "traded": False, "away": 0,
            "armed": False}


def test_trendline_restored_pending_cursor_bound():
    pb = P.TrendlineRetestPlaybook()
    pb.import_state({"processed": 99, "pending": [dict(_PENDING)]})
    assert len(pb.export_state()["pending"]) == 1
    forged = [
        dict(_PENDING, break_bar=5000),      # future break
        dict(_PENDING, a1i=5000),            # future anchor
        dict(_PENDING, away=999),            # instant arm
        dict(_PENDING),                      # duplicate twin
        dict(_PENDING, break_bar=10),        # ancient break
    ]
    pb = P.TrendlineRetestPlaybook()
    pb.import_state({"processed": 99,
                     "pending": [dict(_PENDING)] + forged})
    assert len(pb.export_state()["pending"]) == 1


# ------------------------------------------------ cursor restore

_CURSOR_CLASSES = [
    "QMM5Playbook", "LevelsH4SupBuyPlaybook",
    "KillzoneOpenPlaybook", "JudasSwingPlaybook",
    "TurtleSoupPlaybook", "FVGMidlinePlaybook",
    "InversionPlaybook", "OrderBlockPlaybook",
    "RetracementTrapPlaybook", "VReversalPlaybook",
    "FVGLimitPlaybook", "FVGEdgeM15Playbook",
]


@pytest.mark.parametrize("name", _CURSOR_CLASSES)
@pytest.mark.parametrize("bad", ["99", 99.9, True, -100, 10 ** 12,
                                 None, float("nan")])
def test_restore_cursor_exact_or_reset(name, bad):
    pb = getattr(P, name)()
    pb.import_state({"processed": bad})
    assert pb.export_state()["processed"] == -1
    assert not getattr(pb, "last_error", None)


def test_restore_cursor_classes_exist():
    # The parametrized names must be real exports (no silent skip).
    for name in _CURSOR_CLASSES:
        assert hasattr(P, name), name


# --------------------------------------------- CoW rehearsal

_SCOPE_MODULES = {
    "qm_m5", "qm_m15", "qm_d1", "qm_m15_daily", "levels_h4",
    "levels_qm", "killzone_open", "judas_swing", "fvg_limit",
    "fvg_midline", "fvg_edge_m15", "inversion", "sweep_reversal",
    "turtle_soup", "session_range", "range_regime",
    "mean_reversion", "auction_value", "macd_momentum",
    "trend_following", "trend_momentum", "narrative",
    "order_block", "retracement_trap", "trendline_retest",
    "v_reversal", "vol_expansion"}


def test_cow_readonly_composed_rehearsal():
    """Owner box shape: pandas CoW on + read-only numpy arrays
    (flags.writeable=False) + corrupt bars.  No family crashes
    (last_error stays clean) and the caller's frame is untouched."""
    try:
        pd.options.mode.copy_on_write = True
    except Exception:  # noqa: BLE001,S110 - older pandas:
        pass                    # read-only arrays still rehearse
    frame = _frame(200)
    cols = {}
    for key in frame.columns:
        arr = frame[key].to_numpy(dtype=float).copy()
        if key in ("open", "high", "low", "close"):
            arr[::37] = np.nan
            arr[50] = np.inf
            arr[51] = -5.0
        arr.flags.writeable = False
        cols[key] = arr
    ro = pd.DataFrame(cols, index=frame.index)
    before = {k: ro[k].to_numpy().copy() for k in ro.columns}
    states = MarketReader().read(ro)
    ctx = EngineContext(df=ro, states=states, years=1.0,
                        instrument="XAUUSD")
    seen = set()
    for spec in PLAYBOOK_REGISTRY:
        mod = spec.playbook_class.__module__.rsplit(".", 1)[-1]
        if mod not in _SCOPE_MODULES or mod in seen:
            continue
        seen.add(mod)
        pb = spec.playbook_class()
        for t in range(200):
            pb.live_signal(states, t, df=ro)
        assert not getattr(pb, "last_error", None), (
            spec.name, pb.last_error)
        pb2 = spec.playbook_class()
        pb2.candidates(ctx)
        assert not getattr(pb2, "last_error", None), (
            spec.name, pb2.last_error)
    # macd_momentum's class is not directly registered (hier
    # variants are); rehearse it explicitly.
    pb = MacdMomentumPlaybook()
    for t in range(200):
        pb.live_signal(states, t, df=ro)
    assert not getattr(pb, "last_error", None), pb.last_error
    pb2 = MacdMomentumPlaybook()
    pb2.candidates(ctx)
    assert not getattr(pb2, "last_error", None), pb2.last_error
    seen.add("macd_momentum")
    assert seen == _SCOPE_MODULES
    for key in ro.columns:
        assert np.array_equal(before[key], ro[key].to_numpy(),
                              equal_nan=True), key


def test_registry_stays_139():
    assert len(PLAYBOOK_REGISTRY) == 139
