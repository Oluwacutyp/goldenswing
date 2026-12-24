"""Startup gate wiring: live/startup.py actually runs in the runner.

The gate cluster was test-only and its journal format is not the
runner's, so these tests pin the adapter contract: every phase
checks real runner state, a blocked gate refuses new entries at the
shared order boundary with the reason named, and nothing passes
silently or fakes success.
"""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
from mt5_fakes import FakeMT5

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.startup_gate import run_startup_gate
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # Monday
MAGIC = 260101


def _frame(last_open, freq):
    idx = pd.date_range(end=last_open, periods=5, freq=freq, tz="UTC")
    return pd.DataFrame({"close": [2000.0] * 5}, index=idx)


def _fresh_frames():
    return {
        "H1": _frame("2026-12-14 11:00", "h"),
        "H4": _frame("2026-12-14 08:00", "4h"),   # closes 12:00
        "D1": _frame("2026-12-13 00:00", "D"),    # closes 12-14 00:00
    }


class _Executor:
    def __init__(self, positions=(), fail=False):
        self._positions = list(positions)
        self.fail = fail

    def positions(self, symbol=None):
        if self.fail:
            raise RuntimeError("terminal not answering")
        return list(self._positions)


def _pos(ticket, magic=MAGIC):
    return SimpleNamespace(ticket=ticket, magic=magic, volume=0.01,
                           symbol="XAUUSD", direction=1,
                           entry_price=2000.0, sl=1990.0,
                           alert_id=f"a-{ticket}")


def _journal(tmp_path, records):
    path = tmp_path / "mt5_journal.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


def _gate(tmp_path, executor, frames=None, records=()):
    return run_startup_gate(
        journal_path=_journal(tmp_path, records),
        symbol="XAUUSD", magic=MAGIC, executor=executor,
        frames=frames or _fresh_frames(), now=NOW)


def test_gate_passes_fresh_and_agreeing(tmp_path):
    verdict = _gate(tmp_path, _Executor())
    assert verdict.ready is True
    assert verdict.block_reason is None
    assert verdict.headline.startswith("Startup gate: PASS")
    # Gate state persisted beside the journal.
    gate_dir = tmp_path / "startup_gate"
    assert (gate_dir / "gap_state.json").exists()
    assert (gate_dir / "recovery.json").exists()


def test_gate_adopts_existing_journal_first_run(tmp_path):
    records = [{"type": "open", "alert_id": "a-1", "ticket": 1},
               {"type": "close", "alert_id": "a-1", "ticket": 1,
                "r_net": 1.0}]
    verdict = _gate(tmp_path, _Executor(), records=records)
    assert verdict.ready is True
    assert any("adopted" in line for line in verdict.lines)
    gate_journal = (tmp_path / "startup_gate"
                    / "gate_journal.jsonl").read_text()
    assert "startup_gate_adopted" in gate_journal
    # Second run: state exists, no re-adoption, still passes.
    verdict2 = _gate(tmp_path, _Executor(), records=records)
    assert verdict2.ready is True
    assert not any("adopted" in line for line in verdict2.lines)


def test_gate_blocks_journal_closed_broker_open(tmp_path):
    records = [{"type": "open", "alert_id": "a-7", "ticket": 7},
               {"type": "close", "alert_id": "a-7", "ticket": 7,
                "r_net": -1.0}]
    verdict = _gate(tmp_path, _Executor([_pos(7)]), records=records)
    assert verdict.ready is False
    assert verdict.report.blocking_divergences == ["7"]
    assert "BLOCKED" in verdict.headline
    assert "7" in verdict.headline
    assert verdict.block_reason
    # Restart with the stray position gone: reality clears it.
    verdict2 = _gate(tmp_path, _Executor(), records=records)
    assert verdict2.ready is True
    gate_journal = (tmp_path / "startup_gate"
                    / "gate_journal.jsonl").read_text()
    assert "divergence_cleared" in gate_journal
    assert "startup_gate_auto" in gate_journal


def test_gate_ignores_foreign_magic_and_unknown_positions(tmp_path):
    # Foreign-magic position: not ours, never a divergence.
    # Unknown our-magic position: adoption's job, not a divergence.
    records = [{"type": "close", "alert_id": "a-7", "ticket": 7,
                "r_net": -1.0}]
    verdict = _gate(
        tmp_path,
        _Executor([_pos(7, magic=999), _pos(8)]),
        records=records)
    assert verdict.ready is True


def test_gate_fails_closed_when_broker_unknowable(tmp_path):
    verdict = _gate(tmp_path, _Executor(fail=True))
    assert verdict.ready is False
    assert "BLOCKED" in verdict.headline
    assert verdict.block_reason


def test_gate_records_feed_gap_and_still_passes(tmp_path):
    frames = _fresh_frames()
    frames["H4"] = _frame("2026-12-12 08:00", "4h")  # 2 days stale
    frames["D1"] = _frame("2026-12-11 00:00", "D")
    verdict = _gate(tmp_path, _Executor(), frames=frames)
    assert verdict.ready is True
    assert "FEED GAP" in verdict.headline
    assert verdict.report.gaps_open
    gap_state = json.loads(
        (tmp_path / "startup_gate" / "gap_state.json").read_text())
    assert gap_state["open_gap"] is not None
    # Feed recovers: next start closes the gap and commits recovery.
    verdict2 = _gate(tmp_path, _Executor())
    assert verdict2.ready is True
    assert verdict2.report.gaps_recovered
    gap_state = json.loads(
        (tmp_path / "startup_gate" / "gap_state.json").read_text())
    assert gap_state["open_gap"] is None


def test_gate_halts_on_lost_state_beside_gate_history(tmp_path):
    records = [{"type": "close", "alert_id": "a-1", "ticket": 1,
                "r_net": 1.0}]
    assert _gate(tmp_path, _Executor(), records=records).ready
    (tmp_path / "startup_gate" / "recovery.json").unlink()
    verdict = _gate(tmp_path, _Executor(), records=records)
    assert verdict.ready is False
    assert "state file lost" in verdict.headline


# ------------------------------------------------------------ runner path

class _RecordingSender:
    def __init__(self):
        self.texts = []

    def send_text(self, text, **kw):
        self.texts.append(text)
        return SimpleNamespace(delivered=True, detail="ok")


class _FakeExecutor:
    def __init__(self, positions=()):
        self._positions = list(positions)
        self.orders = []

    def connect(self, **kw):
        return True, "fake connected"

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return []


def _runner(tmp_path, sender=None, executor=None, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        **cfg_kw)
    script = [(2000.0, 2000.30, 0), (2000.10, 2000.40, 1)]
    feed = MT5Feed(MT5FeedConfig(tick_interval=0.001),
                   mt5_module=FakeMT5(tick_script=script))
    return MT5Runner(cfg, feed=feed,
                     executor=executor or _FakeExecutor(),
                     senders=[sender] if sender else [])


def test_gate_runs_in_runner_start_and_surfaces_verdict(tmp_path):
    sender = _RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    runner.run(max_ticks=1)
    assert runner._startup_gate_block is None
    assert runner.startup_gate_line().startswith("Startup gate:")
    assert any(t.startswith("Startup gate:") for t in sender.texts)
    journal = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "mt5 startup gate: Startup gate:" in journal
    assert (tmp_path / "startup_gate" / "gap_state.json").exists()


def test_gate_off_by_config_is_stated_not_silent(tmp_path):
    sender = _RecordingSender()
    runner = _runner(tmp_path, sender=sender,
                     startup_gate_enabled=False)
    runner.run(max_ticks=1)
    assert runner._startup_gate_block is None
    assert "OFF by config" in runner.startup_gate_line()
    assert any("OFF by config" in t for t in sender.texts)


def test_blocked_gate_refuses_order_at_boundary(tmp_path):
    runner = _runner(tmp_path)
    # Pin the evaluation clock to a market-open instant via
    # the stack's data clock (fresh frames end Monday 11:00
    # UTC): with no tick and no stack the order path reads
    # the wall clock, and on a genuinely closed market
    # (Christmas Eve early close, b88) the market-closed
    # guard — judged before the startup gate by design
    # (battery83) — masks the startup-gate refusal under
    # test.  A pinned tick instead would flip the pre-connect
    # feed's connected=False into a dissent refusal (b78).
    runner._stack = SimpleNamespace(frames=_fresh_frames())
    runner._startup_gate_block = "unresolved position divergence(s): ['7']"
    pb = SimpleNamespace(name="fvg_midline")
    # Complete candidate identity (order6a boundary): without
    # invalidation/index/score the identity refusal fires first
    # and the startup gate under test is never reached.
    sig = SimpleNamespace(execution_eligible=True, direction=1,
                          entry_ref=2000.0, invalidation=1990.0,
                          index=100, score=80.0, targets=[2030.0],
                          atr=10.0)
    runner._place_live_order(pb, sig, {})
    assert runner._blocked_leg_counts.get("startup_gate", 0) == 1
    journal = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "order refused fvg_midline: startup gate blocked" in journal
