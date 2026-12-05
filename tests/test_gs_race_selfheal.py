"""GoldenSwing race self-heal: sole getUpdates owner + dry-poll alarm.

Covers: startup duplicate-engine kill (Windows process table, fake
run), the dry-poll outbound alarm (once per episode, market-open
only), text /status answered in the group chat, inline callback taps
with/without GS_TELEGRAM_OWNER_ID, the sync-drain journal line, and
the callback-refusal journal line.  A test changes only when
factually wrong about the intended behaviour, reason named in its
comment.
"""
import json
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from goldenswing.execution.sole_poller import claim_sole_poller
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
_ENGINE_CMD = ("python.exe C:\\Users\\Administrator\\goldenswing\\"
               "scripts\\run_mt5.py")
_OTHER_CMD = "python.exe C:\\tools\\helper.py"
_OANDA_CMD = ("python.exe C:\\Users\\Administrator\\goldenswing\\"
              "goldenswing\\execution\\runner.py")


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


def _rows(*, self_pid=2222, self_created="20261203120000.000000+000"):
    return [
        _cim_row(1111, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(self_pid, self_created, _ENGINE_CMD),
        _cim_row(3333, "20261203100000.000000+000", _OTHER_CMD),
        _cim_row(4444, "20261203103000.000000+000", _OANDA_CMD),
        _cim_row(5555, "20261203113000.000000+000",
                 _ENGINE_CMD + " --no-poll-commands"),
    ]


def test_claim_kills_only_older_duplicate_engine():
    fake = FakeRun(_rows())
    out = claim_sole_poller(own_pid=2222, run=fake)
    assert out["killed"] == [1111]
    assert out["still_present"] == []
    assert fake.taskkills == [1111]
    # Unrelated python, the OANDA loop, and the non-polling engine
    # all survive: the kill matches this engine's entry point only.
    assert set(fake.live) == {2222, 3333, 4444, 5555}
    assert "1111" in out["note"]


def test_claim_skips_when_this_engine_does_not_poll():
    fake = FakeRun(_rows())
    out = claim_sole_poller(own_pid=2222, poll_commands=False, run=fake)
    assert out["killed"] == [] and fake.taskkills == []
    assert set(fake.live) == {1111, 2222, 3333, 4444, 5555}


def test_claim_never_kills_when_table_unreadable():
    def _bad(argv):
        return SimpleNamespace(returncode=1, stdout="garbage{")
    out = claim_sole_poller(own_pid=2222, run=_bad)
    assert out["killed"] == [] and out["still_present"] == []
    assert "unavailable" in out["note"]


def test_claim_non_windows_production_path_kills_nothing():
    # No injected run: on this Linux host the check reports itself
    # unavailable instead of pretending to enumerate.
    out = claim_sole_poller(own_pid=2222)
    assert out["killed"] == [] and "Windows-only" in out["note"]


def test_claim_tie_on_creation_date_kills_lower_pid():
    rows = [
        _cim_row(1000, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(2000, "20261203120000.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2000, run=fake)
    assert out["killed"] == [1000]


def test_claim_reports_kill_refused_not_done():
    rows = [
        _cim_row(9999, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake)
    assert out["killed"] == []
    assert out["still_present"] == [9999]
    assert "could not terminate" in out["note"]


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
    _poll_group(runner, api)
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


# ----------------------------------------------------------- poll-thief lane
# (GS commands still silent after pull 07acfdab: a second getUpdates
# consumer eats them.)  A newer duplicate poller survives the old
# claim (only strictly-older ones die), a dateless duplicate is never
# killable.  Live is MT5 ONLY (owner 2026-12-05): the paper-test
# loop is never listed, named or killed — see
# test_claim_does_not_list_paper_loop_as_consumer.  These tests
# fail on the base and pass with the fix.

_PAPER_CMD = ("python.exe C:\\Users\\Administrator\\goldenswing\\"
              "scripts\\paper_live.py")


def _oanda_rows(*, self_pid=2222,
                self_created="20261203120000.000000+000"):
    return [
        _cim_row(1111, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(self_pid, self_created, _ENGINE_CMD),
        _cim_row(4444, "20261203103000.000000+000", _OANDA_CMD),
    ]


def test_claim_yields_to_newer_duplicate_poller():
    rows = [
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203123000.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake)
    # The newer poller is NOT killed (it is the newest code) and
    # this engine must not poll alongside it: the outcome names it
    # as the poller to yield to.
    assert out["killed"] == []
    assert fake.taskkills == []
    assert out["yield_to"] == [3333]
    assert "3333" in out["note"]
    assert "newer" in out["note"]


def test_claim_kills_older_and_yields_to_newer():
    rows = [
        _cim_row(1111, "20261203110000.000000+000", _ENGINE_CMD),
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203123000.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake)
    assert out["killed"] == [1111]
    assert out["yield_to"] == [3333]
    assert set(fake.live) == {2222, 3333}


def test_claim_kills_dateless_duplicate_with_lower_pid():
    rows = [
        _cim_row(1111, None, _ENGINE_CMD),
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake)
    # A missing CreationDate must not make a duplicate unkillable:
    # PID order is the age proxy when the date is missing.
    assert out["killed"] == [1111]
    assert out["yield_to"] == []


def test_claim_yields_to_dateless_duplicate_with_higher_pid():
    rows = [
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(3333, None, _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake)
    assert out["killed"] == []
    assert fake.taskkills == []
    assert out["yield_to"] == [3333]
    assert "3333" in out["note"]


def test_claim_does_not_list_paper_loop_as_consumer():
    # Live is MT5 ONLY (owner 2026-12-03, re-ruled 2026-12-05):
    # the paper-test loop (runner.py) is NOT a consumer of the
    # MT5 engine's claim — it is not listed, not named, never
    # killed.  The older duplicate engine is still terminated.
    fake = FakeRun(_oanda_rows())
    out = claim_sole_poller(own_pid=2222, run=fake)
    assert out["killed"] == [1111]
    by_pid = {c["pid"]: c for c in out["consumers"]}
    assert 4444 not in by_pid
    assert by_pid[2222]["kind"] == "engine"
    assert by_pid[2222]["relation"] == "self"
    assert "OANDA" not in out["note"]
    assert 4444 not in fake.taskkills


def test_claim_does_not_list_paper_live_loop_as_consumer():
    # Same for the paper/live LiveRunner siblings: listed
    # nowhere, killed never.
    rows = [
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(6666, "20261203113000.000000+000", _PAPER_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake)
    by_pid = {c["pid"]: c for c in out["consumers"]}
    assert 6666 not in by_pid
    assert 6666 not in fake.taskkills  # not listed, never killed
    assert "OANDA" not in out["note"]
    assert "paper_live" not in out["note"]


def test_racing_starters_leave_exactly_one_poller():
    rows = [
        _cim_row(1111, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(2222, "20261203120030.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    # The older starter claims first: it must yield, not poll
    # alongside the newer one.
    older = claim_sole_poller(own_pid=1111, run=fake)
    assert older["yield_to"] == [2222]
    assert older["killed"] == []
    # The newer starter claims: it kills the older one.
    newer = claim_sole_poller(own_pid=2222, run=fake)
    assert newer["killed"] == [1111]
    assert newer["yield_to"] == []
    assert set(fake.live) == {2222}


def _claim_outcome(*, yield_to=None, consumers=None, note=""):
    return {"killed": [], "still_present": [], "checked": 1,
            "yield_to": list(yield_to or []),
            "consumers": list(consumers or []),
            "note": note or "sole-poller check: this is the only "
                            "engine process"}


def test_startup_yields_to_newer_poller_and_stops_polling(
        tmp_path, monkeypatch):
    import goldenswing.execution.sole_poller as _sp

    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    monkeypatch.setattr(
        _sp, "claim_sole_poller",
        lambda *a, **k: _claim_outcome(
            yield_to=[3333],
            note="sole-poller check: newer duplicate engine process "
                 "3333 is polling — this engine yields"))
    runner._claim_getupdates_ownership()
    assert getattr(runner, "_tg_yielded", False) is True
    # A /status update waiting after the yield is never polled.
    api = FakeApi([_update_from("/status", GROUP, OWNER_INT,
                                update_id=5)])
    _poll_group(runner, api)
    assert api.calls == []
    assert not any("MT5 ENGINE STATUS" in t
                   for t in runner.senders[0].texts)


def test_periodic_reclaim_yields_when_newer_poller_appears(
        tmp_path, monkeypatch):
    import goldenswing.execution.sole_poller as _sp

    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_reclaim_every_s = 0  # reclaim on every poll
    calls = {"n": 0}

    def _claim(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return _claim_outcome()
        return _claim_outcome(
            yield_to=[3333],
            note="sole-poller check: newer duplicate engine process "
                 "3333 is polling — this engine yields")

    monkeypatch.setattr(_sp, "claim_sole_poller", _claim)
    api = FakeApi([_update_from("/status", GROUP, OWNER_INT,
                                update_id=5)])
    _poll_group(runner, api)
    assert any("MT5 ENGINE STATUS" in t
               for t in runner.senders[0].texts)
    # A newer poller appears: the next poll yields instead of
    # answering, and says so loudly (outbound alert, not the
    # inbound path).
    api2 = FakeApi([_update_from("/status", GROUP, OWNER_INT,
                                 update_id=6)])
    runner._tg_api = api2
    runner._last_poll = 0.0
    runner._poll_telegram_commands()
    assert api2.calls == []
    assert getattr(runner, "_tg_yielded", False) is True
    assert any("yield" in t.lower() and "3333" in t
               for t in runner.senders[0].texts)


def test_startup_line_names_engine_consumers_and_code(
        tmp_path, monkeypatch):
    # The startup line names the engine consumers and the code
    # version — and never the paper-test loop: live is MT5 only
    # (owner 2026-12-05), so no OANDA line and no
    # GS_TELEGRAM_POLL advice ride the engine's startup ping.
    import goldenswing.execution.sole_poller as _sp

    consumers = [
        {"pid": 2222, "kind": "engine", "script": "run_mt5.py",
         "created": datetime(2026, 12, 5, 0, 12,
                             tzinfo=timezone.utc),
         "started": datetime(2026, 12, 5, 0, 12,
                             tzinfo=timezone.utc),
         "code": "e9f2944a",
         "last_poll_at": None,
         "polling": True, "relation": "self"},
    ]
    monkeypatch.setattr(
        _sp, "claim_sole_poller",
        lambda *a, **k: _claim_outcome(
            consumers=consumers,
            note="sole-poller check: this is the only engine "
                 "process\nconsumers on this box: engine PID 2222 "
                 "(this process, polling, code e9f2944a)"))
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._claim_getupdates_ownership()
    text = "\n".join(runner.senders[0].texts)
    assert "2222" in text
    assert "e9f2944a" in text
    assert "OANDA" not in text
    assert "GS_TELEGRAM_POLL" not in text
