"""Audit P6 demo — command latency + ack-then-result, end to end.

Drives REAL commands through the REAL Telegram poller
(`MT5Runner._poll_telegram_commands`, the same path the live
engine uses), with the test harness's fake transport standing
in for the Bot API:

1. ``/status`` (fast): answered directly, no ack — and a
   ``command_latency`` record lands in the journal with a real
   number.
2. A slow job (a real handler that takes 3s — longer than the
   2.0s ack threshold): the operator gets an acknowledgement
   FIRST (naming the command and the live state), the result
   only AFTER the handler returns, and a second latency
   record with outcome ``acked_then_answered``.

The slow handler is registered in-process for this demo run
only; it is not a shipped command. The journal lives in a
temp dir — no real data is touched.

Usage: python scripts/command_latency_demo.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("GS_TELEGRAM_CHAT_ID", "12345")

from goldenswing.alerts.commands import CommandResult
from goldenswing.execution.mt5_commands import MT5_COMMANDS
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec

OWNER = "12345"


class FakeExecutor:
    def __init__(self):
        self._positions: list = []
        self._pendings: list = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def account_state(self):
        return {"equity": 10000.0}

    def pending_orders(self, symbol=None):
        return list(self._pendings)


class FakeSender:
    def __init__(self):
        self.texts: list[str] = []
        self.markups: list = []
        self.documents: list = []

    def send_text(self, text, silent=False, reply_markup=None):
        self.texts.append(text)
        self.markups.append(reply_markup)
        return SimpleNamespace(delivered=True, detail="ok")

    def send_document(self, path, caption=None):
        self.documents.append((str(path), caption))
        return SimpleNamespace(delivered=True, detail="ok")


class FakeApi:
    """Captures Bot API calls; serves one queued update per poll."""

    def __init__(self, updates):
        self.updates = list(updates)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method, payload):
        self.calls.append((method, payload))
        if method == "getUpdates":
            if self.updates:
                return {"result": [self.updates.pop(0)]}
            return {"result": []}
        return {"ok": True, "result": {}}


def _update(text, update_id=1):
    return {"update_id": update_id,
            "message": {"message_id": 1,
                        "chat": {"id": OWNER, "type": "private"},
                        "from": {"id": int(OWNER)},
                        "text": text}}


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        poll_interval_seconds=0,
        news_pause_enabled=False)
    runner = MT5Runner(cfg, executor=FakeExecutor())
    runner.feed = SimpleNamespace(
        account_state=lambda: {"equity": 10000.0, "balance": 10000.0,
                               "free_margin": 10000.0},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0,
        poll_status=lambda: {"ok": True})
    return runner


def _poll_with(runner, api):
    runner.senders = [FakeSender()]
    runner._tg_api = api
    runner._tg_synced = True
    runner._tg_offset = 0
    runner._last_poll = 0.0
    runner._poll_telegram_commands()


def _latency_records(path):
    out = []
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("type") == "command_latency":
            out.append(rec)
    return out


def _slow_demo_handler(ctx, args):
    """A real slow job: takes 3s, then returns its result."""
    time.sleep(3.0)
    return CommandResult(
        text="demo result: the slow job finished — "
             "this text was sent only after the work was done.")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="gs-p6-demo-"))
    runner = _runner(tmp)
    print("== 1. fast command: /status ==")
    api = FakeApi([_update("/status")])
    t0 = time.monotonic()
    _poll_with(runner, api)
    print(f"   reply sent: {len(runner.senders[0].texts)} message(s)")
    print(f"   ack calls: "
          f"{[m for m, _ in api.calls if m == 'sendMessage']}")
    recs = _latency_records(runner.cfg.journal_path)
    print(f"   journal latency records: {recs}")
    print(f"   wall time: {time.monotonic() - t0:.3f}s")

    print("== 2. slow command: /p6demo (3s handler, 2.0s ack) ==")
    MT5_COMMANDS["/p6demo"] = ("demo slow command (P6 only)",
                               _slow_demo_handler)
    runner._command_router = None
    api2 = FakeApi([_update("/p6demo")])
    t0 = time.monotonic()
    _poll_with(runner, api2)
    elapsed = time.monotonic() - t0
    acks = [p for m, p in api2.calls if m == "sendMessage"]
    print(f"   ack calls: {len(acks)}")
    for ack in acks:
        print(f"   ack text: {ack['text']!r}")
    print(f"   result texts: {runner.senders[0].texts}")
    recs = _latency_records(runner.cfg.journal_path)
    print(f"   journal latency records: {recs}")
    print(f"   wall time: {elapsed:.3f}s")
    print("== 3. /status latency section (operator-visible) ==")
    from goldenswing.execution.mt5_commands import _mt5_status
    res = _mt5_status(runner._command_context(), [])
    for line in (res.text or "").splitlines():
        if "commands:" in line or "Command latency" in line \
                or "/status" in line and "mean=" in line:
            print(f"   {line}")
    print(f"journal: {runner.cfg.journal_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
