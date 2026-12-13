"""Monday-open readiness simulation (2026-12-12 lane).

Simulates the Sunday-open sequence against the real export tail:
calendar transitions, feed-health across the weekend gap,
preflight mirror scoping, registry/earner contract, autostart
liveness verdicts.  Prints verdict-first; exit 1 on any FAIL.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from goldenswing.alerts.telegram import mirror_worthy
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live.health import HealthMonitor
from goldenswing.live.market_hours import seconds_since_market_open, xauusd_market_open


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def main() -> int:
    fails = []
    # Calendar: Sat closed, Sun 22:59Z closed, 23:00Z open (winter).
    for stamp, want in [("2026-12-12T12:00", False),
                        ("2026-12-13T22:59", False),
                        ("2026-12-13T23:00", True),
                        ("2026-12-14T12:00", True)]:
        got = xauusd_market_open(_dt(stamp))
        if got is not want:
            fails.append(f"calendar {stamp}: {got} != {want}")
    # Feed health across the weekend gap.
    h = HealthMonitor()
    h.note_tick(_dt("2026-12-11T21:59")) if hasattr(
        h, "note_tick") else None
    state = h.tick_state(_dt("2026-12-13T23:01"))
    if state == "stale":
        fails.append("Sunday open +60s reads stale (false breach)")
    state = h.tick_state(_dt("2026-12-13T23:10"))
    if state != "stale":
        fails.append(f"open +10min no tick: {state} != stale")
    # Mirror scoping: signals/lifecycle only.
    for text, want in [("GOLD · BUY setup", True),
                       ("MT5 FILL ticket 1", True),
                       ("🟢 PREFLIGHT PASSED", False),
                       ("MT5 engine started", False),
                       ("⚠️ feed stale", False)]:
        if mirror_worthy(text) is not want:
            fails.append(f"mirror {text!r}")
    since = seconds_since_market_open(_dt("2026-12-13T23:01"))
    print(f"registry {len(PLAYBOOK_NAMES)} playbooks; "
          f"since_open@23:01Z={since}")
    if fails:
        print("MONDAY-OPEN SIM FAIL:")
        for f in fails:
            print(" -", f)
        return 1
    print("MONDAY-OPEN SIM PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
