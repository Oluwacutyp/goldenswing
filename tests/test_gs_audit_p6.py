"""GoldenSwing audit P6 — Telegram and operator experience.

Pins (all failing-first on base a8de4507, before any
implementation — the lane tree IS base code until the
implementation lands, so these fail for real behavioral
reasons; imports of the new module are deferred inside the
tests, the shape the existing file uses for
``effective_owner_gate``):

1. Latency is measured end-to-end on the real command path:
   a real /status through the real poller leaves a
   ``command_latency`` record in the journal with a real
   number.
2. A slow job sends an ack BEFORE the result, and the result
   is never sent before the handler returns.
3. An ack never claims completion; a premature "done" is
   detected as a completion claim.
4. A response names real current state (feed, positions),
   not a canned line — the ack's state line and the /status
   Command latency section read the live system.
5. Commands with no latency measurement are named
   (the gap, not hidden).
6. A fast command gets no ack (the ack is for slow jobs
   only).
"""
import json
import threading
import time

from test_mt5_telegram_control import OWNER, FakeApi, FakeSender, _poll_with, _runner


def _owner_update(text, update_id=1):
    """An owner message update: the gate is sender-keyed (the
    positive chat id derives the owner user id), so the update
    must carry ``from`` — the bare ``_update`` helper has no
    sender and is gated out."""
    return {"update_id": update_id,
            "message": {"message_id": 1,
                        "chat": {"id": OWNER, "type": "private"},
                        "from": {"id": int(OWNER)},
                        "text": text}}


def _latency_records(runner):
    """command_latency records from the runner's journal file."""
    path = runner.cfg.journal_path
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


def _slow_handler(seconds, done_event):
    """A handler that really takes ``seconds`` — a slow job."""
    from goldenswing.alerts.commands import CommandResult

    def _handler(ctx, args):
        time.sleep(seconds)
        done_event.set()
        return CommandResult(
            text="slow result: the work is finished now.")
    return _handler


def test_latency_recorded_on_real_command_path(tmp_path):
    """A real /status through the real poller leaves a latency
    record with a real number in the journal."""
    runner = _runner(tmp_path)
    api = FakeApi([_owner_update("/status")])
    _poll_with(runner, api)
    # The dispatcher is async past the ack threshold: under
    # load the reply + latency record land on the worker, so
    # wait for them like the slow-command pins below instead
    # of asserting in the same instant (battery3 2026-12-13).
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and not (
            runner.senders[0].texts
            and _latency_records(runner)):
        time.sleep(0.005)
    assert runner.senders[0].texts, "no reply was sent at all"
    recs = _latency_records(runner)
    assert recs, "no command_latency record in the journal"
    rec = recs[-1]
    assert rec["command"] == "/status"
    assert isinstance(rec["latency_s"], (int, float))
    assert 0 < rec["latency_s"] < 60, rec
    assert rec["outcome"] == "answered"


def test_slow_command_acks_before_result(tmp_path, monkeypatch):
    """A slow job sends an ack BEFORE the result, and the result
    is never sent before the handler returns.

    Command-latency lane: the dispatcher no longer joins the
    slow job — the poll thread returns promptly after the ack
    and the worker delivers the result when the job finishes.
    The ack-before-result order still holds, and the poller
    being free is now part of the pin.

    Deterministic shape (battery37): the handler is gated on
    an event the test releases, so "still running" is a fact,
    not a sleep race; and the poll runs WITHOUT _poll_with,
    whose battery36 worker-drain waits for delivery by design
    — draining here would make the poller-free pin false by
    construction (the drain, not the dispatcher, joins).
    """
    import os

    from goldenswing.alerts.commands import CommandResult
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    done = threading.Event()
    release = threading.Event()

    def _gated_handler(ctx, args):
        # Bounded wait: a broken test must not wedge the worker.
        release.wait(timeout=10.0)
        done.set()
        return CommandResult(
            text="slow result: the work is finished now.")

    monkeypatch.setitem(MT5_COMMANDS, "/p6slow",
                        ("test slow command (P6)", _gated_handler))
    runner = _runner(tmp_path)
    runner._command_router = None
    # Test seam: the ack threshold (production default 0.25s).
    runner._command_ack_after_s = 0.05
    api = FakeApi([_owner_update("/p6slow")])
    runner.senders = [FakeSender()]
    runner._tg_api = api
    runner._tg_synced = True
    runner._tg_offset = 0
    runner._last_poll = 0.0
    old_env = os.environ.get("GS_TELEGRAM_CHAT_ID")
    os.environ["GS_TELEGRAM_CHAT_ID"] = OWNER
    started = time.monotonic()
    poll_thread = threading.Thread(
        target=runner._poll_telegram_commands, daemon=True)
    try:
        poll_thread.start()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            acks = [p for m, p in api.calls if m == "sendMessage"]
            if acks:
                break
            time.sleep(0.005)
        acks = [p for m, p in api.calls if m == "sendMessage"]
        assert acks, "slow job stayed silent — no ack was sent"
        ack_text = acks[0]["text"]
        # The ack arrives while the handler is still gated: no
        # result may exist yet.
        assert not done.is_set(), "handler finished before the ack"
        assert not runner.senders[0].texts, \
            "result sent before the handler returned"
        # The ack names the command and never claims completion.
        assert "/p6slow" in ack_text
        from goldenswing.execution.command_latency import completion_claimed
        assert not completion_claimed(ack_text), ack_text
        # The poller is free: it returned after the ack instead
        # of joining the gated job.
        poll_thread.join(timeout=5.0)
        assert not poll_thread.is_alive(), \
            "poll thread still joined to the slow job"
        assert not done.is_set(), \
            "handler finished before the poller returned"
        # Hold the gate past 0.3s so the latency pin below is a
        # lower bound the sleep guarantees, then release.
        remaining = started + 0.4 - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
    finally:
        release.set()
        if old_env is None:
            os.environ.pop("GS_TELEGRAM_CHAT_ID", None)
        else:
            os.environ["GS_TELEGRAM_CHAT_ID"] = old_env
    # The worker delivers the result when the job finishes.
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not runner.senders[0].texts:
        time.sleep(0.005)
    assert done.is_set(), "handler never finished"
    assert runner.senders[0].texts, "no result after the work"
    assert "slow result" in runner.senders[0].texts[0]
    recs = _latency_records(runner)
    assert recs and recs[-1]["command"] == "/p6slow"
    assert recs[-1]["outcome"] == "acked_then_answered"
    assert recs[-1]["latency_s"] >= 0.3, recs[-1]

def test_ack_never_claims_completion(tmp_path):
    """For every registered command the ack text never claims
    the work is done — and a premature 'done' IS detected."""
    from goldenswing.execution.command_latency import ack_text, completion_claimed
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    for name in sorted(MT5_COMMANDS):
        text = ack_text(name, "feed: connected · 0 open positions")
        assert not completion_claimed(text), (name, text)
    # The detector itself works: a premature claim is caught.
    assert completion_claimed("Done! Here is your report.")
    assert completion_claimed("backtest complete.")
    assert completion_claimed("Finished — all set.")
    assert not completion_claimed("Working on /harvest — "
                                   "building the bundle…")


def test_response_names_real_state(tmp_path, monkeypatch):
    """The ack's state line and the /status latency section
    name real live state, not a canned line."""
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    done = threading.Event()
    monkeypatch.setitem(MT5_COMMANDS, "/p6slow",
                        ("test slow command (P6)",
                         _slow_handler(0.3, done)))
    runner = _runner(tmp_path)
    runner._command_router = None
    runner._command_ack_after_s = 0.05
    api = FakeApi([_owner_update("/p6slow")])
    _poll_with(runner, api)
    acks = [p for m, p in api.calls if m == "sendMessage"]
    assert acks, "no ack to inspect"
    ack_text = acks[0]["text"]
    # Real state from the live ctx: feed ok, zero positions.
    assert "feed: connected" in ack_text, ack_text
    assert "0 open positions" in ack_text, ack_text
    # /status now carries the latency measurement — the
    # measurement is operator-visible on the default hub (one
    # compact line in the Engine section) and the full
    # per-command table lives in `/status details`.
    runner2 = _runner(tmp_path)
    api2 = FakeApi([_owner_update("/status")])
    _poll_with(runner2, api2)
    assert runner2.senders[0].texts
    from goldenswing.execution.mt5_commands import _mt5_status
    res = _mt5_status(runner2._command_context(), [])
    assert res is not None and res.text
    assert "commands:" in res.text, res.text
    assert "`/status`" in res.text
    res_details = _mt5_status(runner2._command_context(),
                              ["details"])
    assert res_details is not None and res_details.text
    assert "Command latency" in res_details.text, res_details.text
    assert "/status" in res_details.text
    assert "mean=" in res_details.text


def test_unmeasured_commands_named(tmp_path):
    """Commands with no latency measurement are named — the
    gap is visible, not hidden."""
    from goldenswing.execution.command_latency import CommandLatency
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    rec = CommandLatency()
    missing = rec.unmeasured(MT5_COMMANDS.keys())
    assert set(missing) == set(MT5_COMMANDS.keys())
    runner = _runner(tmp_path)
    api = FakeApi([_owner_update("/status")])
    _poll_with(runner, api)
    latency = getattr(runner, "_command_latency", None)
    assert latency is not None, "no latency recorder on the runner"
    missing = latency.unmeasured(MT5_COMMANDS.keys())
    assert "/status" not in missing
    assert "/harvest" in missing, missing


def test_fast_command_gets_no_ack(tmp_path):
    """A fast command answers directly — no ack, just the
    result. The ack is for slow jobs only."""
    runner = _runner(tmp_path)
    api = FakeApi([_owner_update("/status")])
    _poll_with(runner, api)
    assert runner.senders[0].texts, "no reply was sent at all"
    acks = [p for m, p in api.calls if m == "sendMessage"]
    assert not acks, f"fast command got an ack: {acks}"
    recs = _latency_records(runner)
    assert recs and recs[-1]["outcome"] == "answered"
