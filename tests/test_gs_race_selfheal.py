"""GoldenSwing race self-heal: command path + dry-poll alarm.

Covers: the dry-poll outbound alarm (once per episode, market-open
only), text /status answered in the group chat, inline callback taps
with/without GS_TELEGRAM_OWNER_ID, the sync-drain journal line, and
the callback-refusal journal line.  The sole-poller claim tests
that used to live here are deleted with the claim (2026-12-07
started-one shape: the supervisor's startup clear is the only
duplicate mechanism).  _cim_row + FakeRun stay as the shared
Windows-table fixture for the supervisor field-clear tests.
A test changes only when factually wrong about the intended
behaviour, reason named in its comment.
"""
import json
import os
import time
from types import SimpleNamespace

from tests.test_mt5_telegram_control import (
    FakeApi,
    FakeSender,
    _callback,
    _runner,
    _update_from,
)

OWNER = "12345"
OWNER_INT = 12345
GROUP = "-1004381594376"

_PS = "powershell"


def _cim_row(pid, created, cmd):
    return {"ProcessId": pid, "CreationDate": created,
            "CommandLine": cmd}


class FakeRun:
    """Stateful fake Windows process table.

    powershell list calls return the CURRENT live set as CIM JSON;
    taskkill removes the pid (returncode 1 for pid 9999, the
    refuse-to-die case); anything else returns ok.
    """

    def __init__(self, rows):
        self.live = {r["ProcessId"]: dict(r) for r in rows}
        self.taskkills: list[int] = []

    def __call__(self, argv):
        if argv[0] == _PS:
            rows = [dict(r) for r in self.live.values()]
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps(rows))
        if argv[0] == "taskkill":
            pid = int(argv[2])
            self.taskkills.append(pid)
            if pid == 9999:
                return SimpleNamespace(returncode=1, stdout="")
            self.live.pop(pid, None)
            return SimpleNamespace(returncode=0, stdout="")
        if argv[0] == "wmic":
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(returncode=0, stdout="")


def _poll_group(runner, api, *, owner_id=None, synced=True):
    """Drive _poll_telegram_commands as the group-chat owner."""
    old_chat = os.environ.get("GS_TELEGRAM_CHAT_ID")
    old_user = os.environ.get("GS_TELEGRAM_OWNER_ID")
    os.environ["GS_TELEGRAM_CHAT_ID"] = GROUP
    if owner_id is None:
        os.environ.pop("GS_TELEGRAM_OWNER_ID", None)
    else:
        os.environ["GS_TELEGRAM_OWNER_ID"] = str(owner_id)
    try:
        runner.senders = [FakeSender()]
        runner._tg_api = api
        runner._tg_synced = synced
        runner._tg_offset = 0
        runner._last_poll = 0.0
        runner._poll_telegram_commands()
    finally:
        if old_chat is None:
            os.environ.pop("GS_TELEGRAM_CHAT_ID", None)
        else:
            os.environ["GS_TELEGRAM_CHAT_ID"] = old_chat
        if old_user is None:
            os.environ.pop("GS_TELEGRAM_OWNER_ID", None)
        else:
            os.environ["GS_TELEGRAM_OWNER_ID"] = old_user


def _journal_notes(runner):
    return [r.get("text", "") for r in runner.journal.records()
            if r.get("type") == "note"]


def test_text_status_in_group_chat_is_answered(tmp_path):
    runner = _runner(tmp_path)
    upd = _update_from("📊 Status", GROUP, OWNER_INT, update_id=5)
    api = FakeApi([upd])
    # Owner gate (telegram lane): group text commands require the
    # configured owner user id, same as callback taps.
    _poll_group(runner, api, owner_id=OWNER_INT)
    # Dispatch runs on a worker thread (ack after 0.25s, result
    # delivered by the worker): under battery load the reply can
    # land after the poll returns — wait for delivery, bounded.
    deadline = time.monotonic() + 30.0
    while not runner.senders[0].texts \
            and time.monotonic() < deadline:
        time.sleep(0.05)
    assert runner.senders[0].texts
    assert "MT5 ENGINE STATUS" in runner.senders[0].texts[0]


def test_sync_drain_is_journaled_not_silent(tmp_path):
    runner = _runner(tmp_path)
    runner._tg_synced = False
    # FakeApi serves one update per poll: the first poll drains that
    # one stale update (the second arrives after sync and is answered).
    api = FakeApi([_update_from("/status", GROUP, OWNER_INT, update_id=1),
                   _update_from("/status", GROUP, OWNER_INT, update_id=2)])
    _poll_group(runner, api, synced=False)
    notes = _journal_notes(runner)
    assert any("drained 1 stale" in n for n in notes)


def test_callback_tap_answered_with_owner_id(tmp_path):
    runner = _runner(tmp_path)
    cb = _callback("mt5:status", chat_id=int(GROUP), from_id=OWNER_INT)
    cb["callback_query"]["message"]["chat"]["type"] = "group"
    api = FakeApi([cb])
    _poll_group(runner, api, owner_id=OWNER_INT)
    assert any(m == "answerCallbackQuery" for m, _ in api.calls)
    notes = _journal_notes(runner)
    assert not any("callback tap refused" in n for n in notes)


def test_callback_tap_refused_and_journaled_without_owner_id(tmp_path):
    runner = _runner(tmp_path)
    cb = _callback("mt5:status", chat_id=int(GROUP), from_id=OWNER_INT)
    cb["callback_query"]["message"]["chat"]["type"] = "group"
    api = FakeApi([cb])
    _poll_group(runner, api, owner_id=None)
    # Refused: no answerCallbackQuery with a real answer, and the
    # refusal leaves a journal line naming the sender.
    assert not any(m == "editMessageText" for m, _ in api.calls)
    notes = _journal_notes(runner)
    assert any("callback tap refused (not owner)" in n
               and str(OWNER_INT) in n for n in notes)


def _dry_runner(tmp_path, *, after=3, after_cold=5):
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_api = lambda method, payload: {"ok": True, "result": []}
    runner._tg_synced = True
    runner._tg_offset = 0
    runner._tg_last_poll = 0.0
    runner._tg_dry_alarm_after = after
    runner._tg_dry_alarm_after_cold = after_cold
    runner._tg_last_fresh_tick_ts = time.time()
    return runner


def _dry_poll(runner, n):
    for _ in range(n):
        runner._last_poll = 0.0
        runner._poll_telegram_commands()


def _alarms(runner):
    return [t for t in runner.senders[0].texts
            if "may be stolen" in t]


def test_dry_poll_alarms_once_per_episode(tmp_path):
    runner = _dry_runner(tmp_path)
    runner._tg_updates_total = 1  # channel proved live this run
    _dry_poll(runner, 3)
    assert len(_alarms(runner)) == 1
    assert "3 polls" in _alarms(runner)[0]
    _dry_poll(runner, 3)
    assert len(_alarms(runner)) == 1  # no second alarm, same episode
    # One update ends the episode and re-arms the alarm.
    runner._tg_api = lambda method, payload: {
        "ok": True, "result": [{"update_id": 9, "message": {
            "message_id": 1, "chat": {"id": GROUP, "type": "group"},
            "from": {"id": OWNER_INT}, "text": "hi"}}]}
    runner._last_poll = 0.0
    runner._poll_telegram_commands()
    runner._tg_api = lambda method, payload: {"ok": True, "result": []}
    _dry_poll(runner, 3)
    assert len(_alarms(runner)) == 2


def test_dry_poll_silent_when_market_closed(tmp_path):
    runner = _dry_runner(tmp_path)
    runner._tg_updates_total = 1
    runner._tg_last_fresh_tick_ts = None  # no fresh ticks: quiet night
    _dry_poll(runner, 6)
    assert _alarms(runner) == []


def test_dry_poll_cold_backstop(tmp_path):
    runner = _dry_runner(tmp_path)
    # Channel never proved live: the short window must NOT fire.
    assert runner._tg_updates_total == 0
    _dry_poll(runner, 3)
    assert _alarms(runner) == []
    _dry_poll(runner, 2)
    assert len(_alarms(runner)) == 1


def test_dry_poll_alarm_names_the_thief(tmp_path):
    # The alarm names the thief — the duplicate engine — and
    # nothing else: live is MT5 only (owner 2026-12-05), so no
    # OANDA loop and no GS_TELEGRAM_POLL advice ride the alarm.
    runner = _dry_runner(tmp_path)
    runner._tg_updates_total = 1
    _dry_poll(runner, 3)
    text = _alarms(runner)[0]
    assert "duplicate engine" in text
    assert "OANDA" not in text
    assert "GS_TELEGRAM_POLL" not in text
