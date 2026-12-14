"""Battery9 lane audit: capped pump on junk ticks terminates;
Friday-close gate is 15:00 ET (DST-aware), not 20:00 UTC."""
from datetime import datetime, timezone
from types import SimpleNamespace

from goldenswing.execution.entry_gates import is_friday_close
from goldenswing.feed.mt5 import TickPump


def test_capped_pump_on_junk_ticks_terminates():
    class _JunkFeed:
        cfg = SimpleNamespace(tick_interval=0.0)

        def tick(self):
            return {"time": 1000, "bid": 2000.0, "ask": 2000.3}

    pump = TickPump(_JunkFeed(), interval=0.0)
    delivered = pump.run(lambda t: None, max_ticks=2,
                         on_error=lambda e: None)
    assert delivered == 0


def test_friday_close_is_15_et_dst_aware():
    # Fri 2026-10-16: EDT (UTC-4). 18:59 UTC = 14:59 EDT open;
    # 19:00 UTC = 15:00 EDT closed.
    assert not is_friday_close(
        datetime(2026, 10, 16, 18, 59, tzinfo=timezone.utc), 15)
    assert is_friday_close(
        datetime(2026, 10, 16, 19, 0, tzinfo=timezone.utc), 15)
    # Fri 2026-12-18: EST (UTC-5). 19:59 UTC = 14:59 EST open;
    # 20:00 UTC = 15:00 EST closed.
    assert not is_friday_close(
        datetime(2026, 12, 18, 19, 59, tzinfo=timezone.utc), 15)
    assert is_friday_close(
        datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc), 15)
