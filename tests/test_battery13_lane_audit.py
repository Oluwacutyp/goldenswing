"""Battery13 reds pinned: corrupt elapsed, huge desk entry,
fake ticks inside the window, snapshot status timeout floor."""
import math
from datetime import datetime, timedelta, timezone

from mt5_fakes import FakeMT5

from goldenswing.execution import source_snapshot
from goldenswing.execution.consolidated_desk import DeskProposal
from goldenswing.live.atr_regime import remaining_time_stop

NAN, INF, HUGE = float("nan"), float("inf"), 10 ** 400


def test_remaining_time_stop_corrupt_elapsed_is_passed():
    for bad in (NAN, INF, -INF, "3", None, True, HUGE, -HUGE):
        assert remaining_time_stop(bad, 5) == 0
    # intel6b: negative elapsed joins the corrupt set — not
    # zero elapsed handing back the full stop.
    assert remaining_time_stop(-5, 8) == 0
    assert remaining_time_stop(3, 8) == 5
    assert remaining_time_stop(8, 8) == 0


def test_planned_r_huge_entry_no_crash():
    p = DeskProposal(playbook="qm_m5", direction=1, entry=HUGE,
                     stop=1.0, tp1=2.0)
    assert p.planned_r() == 0.0
    p = DeskProposal(playbook="qm_m5", direction=1, entry=100.0,
                     stop=HUGE, tp1=110.0)
    assert p.planned_r() == 0.0
    p = DeskProposal(playbook="qm_m5", direction=1, entry=100.0,
                     stop=90.0, tp1=110.0, tp2=120.0)
    assert p.planned_r() == 2.0


def test_fake_ticks_inside_window():
    fake = FakeMT5()
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=1)
    rows = fake.copy_ticks_range("XAUUSD", start, end, 0)
    assert len(rows) == 3
    for t in rows["time"]:
        assert start.timestamp() <= t < end.timestamp()


def test_snapshot_status_timeout_floor(monkeypatch):
    seen = {}

    def fake_git_out(argv, root, timeout=3.0):
        seen[argv[0]] = timeout
        return "abc1234\n" if argv[0] == "rev-parse" else ""

    monkeypatch.setattr(source_snapshot, "_git_out", fake_git_out)
    snap = source_snapshot.capture_source_snapshot(timeout=0.01)
    assert snap["dirty_tree"] is False
    assert seen["status"] >= 15.0
    assert math.isfinite(seen["status"])
