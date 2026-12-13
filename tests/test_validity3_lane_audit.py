"""Validity lane 3: pending re-judgment integration.

- A NaN tick must not fabricate a second zone touch.
- A crash mid-judgment must not stamp the bar as judged.
- Conviction memory survives restart (persisted per ticket).
"""
import types

import pandas as pd

from goldenswing.execution import validity as V
from goldenswing.execution.mt5_runner import MT5Runner, PendingOrderState


def _runner(mid=100.0, tmp_path=None):
    r = object.__new__(MT5Runner)
    r._last_tick = {"mid": mid}
    r.cfg = types.SimpleNamespace(
        score_decay_floor=None, min_score=50,
        journal_path=(tmp_path / "journal.jsonl")
        if tmp_path else None)
    r.journal = types.SimpleNamespace(
        log_note=lambda *a, **k: None)
    r._validity_weights = V.EvidenceWeights()
    r._validity_watches = []
    r._pending_orders = {}
    r._stack = None
    r._live_setup = {}
    if tmp_path is not None:
        r._pending_validity_path = (
            tmp_path / "pending_validity.json")
        r._pending_validity_saved = {}
    return r


def _state():
    s = object.__new__(PendingOrderState)
    s.ticket = 7
    s.playbook = "qm_m5"
    s.direction = 1
    s.level = 100.0
    s.invalidation = 95.0
    s.tp = 110.0
    s.kind = "limit"
    s.zone = {"bottom": 98.0, "top": 102.0}
    s.placed_score = 70
    s.entry_placed_bar = 0
    s.validity = None
    s.last_verdict = None
    s.bars_in_zone = 0
    s.touches = 0
    s.ladder_levels = []
    s.ladder_lots = []
    s.sig = None
    return s


def _frame(n):
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.0] * n},
        index=pd.date_range("2026-12-01", periods=n,
                            freq="h", tz="UTC"))


def test_nan_tick_fabricates_no_second_touch():
    r, s = _runner(), _state()
    for i, mid in enumerate([100.0, float("nan"), 100.0]):
        r._last_tick = {"mid": mid}
        r._rejudge_pending(s, clock="H1", stats={},
                           frame=_frame(3 + i))
    assert s.touches == 1
    assert s.bars_in_zone == 2


def test_crash_does_not_stamp_bar_judged(monkeypatch):
    r, s = _runner(), _state()
    frame = _frame(5)

    def boom(ctx):
        raise RuntimeError("boom")

    monkeypatch.setattr(V, "gather_evidence", boom)
    try:
        r._rejudge_pending(s, clock="H1", stats={}, frame=frame)
    except RuntimeError:
        pass
    assert s.validity.bars_judged == 0
    assert s.touches == 0
    monkeypatch.undo()
    r._rejudge_pending(s, clock="H1", stats={}, frame=frame)
    assert s.validity.bars_judged == 1
    assert s.touches == 1


def test_conviction_memory_survives_restart(tmp_path):
    r, s = _runner(tmp_path=tmp_path), _state()
    r._pending_orders[7] = s
    for i in range(3):
        r._rejudge_pending(s, clock="H1", stats={},
                           frame=_frame(3 + i))
    conv = s.validity.conviction
    judged = s.validity.bars_judged
    assert (tmp_path / "pending_validity.json").exists()
    # Fresh runner (restart): adoption restores the memory.
    r2 = _runner(tmp_path=tmp_path)
    r2._load_pending_validity()
    s2 = _state()
    r2._restore_pending_validity(s2)
    assert s2.validity.bars_judged == judged
    assert abs(s2.validity.conviction - conv) < 0.01
    assert s2.touches == s.touches
    assert s2.zone == s.zone


def test_corrupt_persisted_validity_is_absent(tmp_path):
    (tmp_path / "pending_validity.json").write_text(
        '{"7": {"log_odds": "junk", "touches": -3}}')
    r = _runner(tmp_path=tmp_path)
    r._load_pending_validity()
    s = _state()
    s.validity = None
    r._restore_pending_validity(s)
    # Junk restores nothing harmful: sane conviction, no
    # negative touches.
    if s.validity is not None:
        assert 0.0 < s.validity.conviction < 1.0
    assert s.touches >= 0
