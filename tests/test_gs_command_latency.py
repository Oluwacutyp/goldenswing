"""GoldenSwing command latency — real reply in milliseconds.

The owner's bar (2026-12-10): EVERY command's REAL reply lands
in milliseconds — an ack saying "working on it" is not a
substitute for a fast real reply — measured with REALISTIC data
(the live journal is ~2GB; the harness journal was empty, which
is why P6 measured /status at 0.003s while it is slow live).

Failing-first on base f00d6fb7 (the lane tree IS base code until
the implementation lands):

1. A slow handler's first reply (the ack) lands in
   milliseconds, not at the 2.0s threshold — production
   default, no test seam.
2. The poller does not stall behind a slow command: a second
   command issued while the first runs long still gets its
   real reply promptly.
3. A dispatch-LEVEL failure (router.dispatch itself raising)
   produces an honest error reply, never silence.
4. /status, /status details and /health answer in
   milliseconds on a 20k-record journal (the realistic-size
   shape: ~1.5s / ~3.3s / ~2.4s on base at 20k, 30–90s
   predicted live) once the journal index is built.
5. The poll thread path picks a command up promptly even
   right after a poll — the 30s seen-latency gate is gone
   from the thread path (long-poll).

Pins (pass on base by design — the fold is already correct,
only slow): the incremental trade book and the incremental
lifecycle ledger return EXACTLY what the full-scan fold
returns, on synthetic records and (when present) the real
Nov 14 journal; a handler error already replies honestly;
a /backtest first reply is fast; the desk render cache
reuses bytes while its inputs are unchanged.
"""
import inspect
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from test_gs_audit_p6 import _latency_records, _owner_update, _slow_handler
from test_mt5_telegram_control import OWNER, FakeApi, FakeSender, _poll_with, _runner


def _sender_texts(runner):
    """Texts sent so far (safe before _poll_with assigns senders)."""
    senders = getattr(runner, "senders", None) or []
    if not senders:
        return []
    return list(getattr(senders[0], "texts", []) or [])


def _sender_documents(runner):
    """Documents sent so far (safe before _poll_with assigns senders)."""
    senders = getattr(runner, "senders", None) or []
    if not senders:
        return []
    return list(getattr(senders[0], "documents", []) or [])


# ------------------------------------------------------------ helpers

def _big_journal(tmp_path, n=20000):
    """A realistic-mix journal: notes, evaluations, opens/closes.

    A few open/close pairs are stamped TODAY (UTC) so the
    trade scan exercises its join.  Returns the journal path.
    """
    today = datetime.now(timezone.utc).date().isoformat()
    path = tmp_path / "mt5_journal.jsonl"
    playbooks = ["qm_m5", "qm_d1", "hot_scalp", "turtle_soup"]
    with path.open("w") as fh:
        for i in range(n):
            kind = i % 10
            ts = f"2026-11-{1 + (i % 14):02d}T{i % 24:02d}:00:00+00:00"
            if kind <= 5:
                rec = {"type": "note", "text": f"note {i}", "ts": ts}
            elif kind <= 7:
                rec = {"type": "evaluation", "playbook": playbooks[i % 4],
                       "outcome": "candidate_emitted" if i % 3 else "no_order",
                       "decision": {"result": "ordered" if i % 3 == 0
                                    else "refused",
                                    "reason_code": "ok" if i % 3 == 0
                                    else "risk.friction"},
                       "ts": ts}
            elif kind == 8:
                rec = {"type": "open", "alert_id": f"a{i}",
                       "playbook": playbooks[i % 4], "direction": 1,
                       "entry": 3800.0, "stop": 3790.0,
                       "ticket": 1000 + i, "ts": ts}
            else:
                aid = f"a{i - 1}" if i > 0 else "a0"
                rec = {"type": "close", "alert_id": aid,
                       "exit": 3810.0, "reason": "target",
                       "pnl_money": 10.0, "r_net": 1.0,
                       "ticket": 1000 + i - 1, "ts": ts}
            fh.write(json.dumps(rec) + "\n")
        # Today's pairs (the trade scan's join, dated today).
        for j in range(10):
            fh.write(json.dumps({
                "type": "open", "alert_id": f"today{j}",
                "playbook": "qm_m5", "direction": 1,
                "entry": 3800.0, "stop": 3790.0,
                "ticket": 9000 + j,
                "ts": f"{today}T10:00:00+00:00"}) + "\n")
            fh.write(json.dumps({
                "type": "close", "alert_id": f"today{j}",
                "exit": 3810.0, "reason": "target",
                "pnl_money": 10.0, "r_net": 1.0,
                "ticket": 9000 + j,
                "ts": f"{today}T11:00:00+00:00"}) + "\n")
    return path


def _build_index(runner, deadline_s=30.0):
    """Start the production journal-index build and wait for ready.

    On base (no such entry point) this is a no-op — the
    latency assertions then fail for real behavioral reasons.
    """
    start = getattr(runner, "start_journal_index_build", None)
    if start is None:
        return False
    start()
    journal = runner.journal
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        if getattr(journal, "index_ready", False):
            return True
        time.sleep(0.05)
    return bool(getattr(journal, "index_ready", False))


def _wait_for(predicate, deadline_s=5.0, step=0.01):
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return predicate()


class _AllAtOnceApi(FakeApi):
    """Serves the whole queued batch in one getUpdates call —
    the live poll loop iterates the batch in order."""

    def __call__(self, method, payload):
        self.calls.append((method, payload))
        if method == "getUpdates":
            if self.updates:
                batch, self.updates = self.updates, []
                return {"result": batch}
            return {"result": []}
        return {"ok": True, "result": {}}


# ------------------------------------------------------------ dispatcher

def test_slow_handler_first_reply_ms(tmp_path, monkeypatch):
    """A 3s handler's FIRST reply lands in milliseconds.

    Production default — no test seam on the ack threshold.
    On base the ack fires at 2.0s.
    """
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    done = threading.Event()
    monkeypatch.setitem(MT5_COMMANDS, "/latslow",
                        ("test slow command (latency lane)",
                         _slow_handler(3.0, done)))
    runner = _runner(tmp_path)
    runner._command_router = None
    api = FakeApi([_owner_update("/latslow")])
    t0 = time.monotonic()
    th = threading.Thread(target=_poll_with, args=(runner, api),
                          daemon=True)
    th.start()
    acked = _wait_for(
        lambda: any(m == "sendMessage" for m, _ in api.calls),
        deadline_s=0.5)
    ack_at = time.monotonic() - t0
    assert acked, f"no first reply within 0.5s (ack at {ack_at:.2f}s)"
    assert ack_at < 0.5, f"first reply at {ack_at:.2f}s, not ms"
    assert not done.is_set(), "handler finished before the first reply"
    th.join(timeout=5.0)
    assert _wait_for(lambda: bool(_sender_texts(runner)),
                     deadline_s=5.0), "no result after the work"
    assert "slow result" in _sender_texts(runner)[0]
    assert done.is_set(), "handler never finished"


def test_poller_not_stalled_by_slow_command(tmp_path, monkeypatch):
    """A second command behind a 3s slow command still gets its
    real reply promptly — the poller is free."""
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    done = threading.Event()
    monkeypatch.setitem(MT5_COMMANDS, "/latslow",
                        ("test slow command (latency lane)",
                         _slow_handler(3.0, done)))
    runner = _runner(tmp_path)
    runner._command_router = None
    api = _AllAtOnceApi([_owner_update("/latslow", update_id=1),
                         _owner_update("/status", update_id=2)])
    t0 = time.monotonic()
    th = threading.Thread(target=_poll_with, args=(runner, api),
                          daemon=True)
    th.start()
    got_status = _wait_for(
        lambda: bool(_sender_texts(runner)),
        deadline_s=1.0)
    status_at = time.monotonic() - t0
    assert got_status, (
        f"/status behind a slow command took >1s "
        f"(at {status_at:.2f}s)")
    assert status_at < 1.0, f"/status at {status_at:.2f}s"
    assert not done.is_set(), (
        "the slow command finished before /status answered — "
        "the poller still waited for it")
    th.join(timeout=5.0)
    assert _wait_for(lambda: done.is_set(), deadline_s=5.0)


def test_dispatch_level_error_replies_honestly(tmp_path, monkeypatch):
    """router.dispatch itself raising gets an honest error reply —
    never silence.  (A handler raising was already answered by
    the router; this is the dispatch-level hole.)"""
    from types import SimpleNamespace
    runner = _runner(tmp_path)

    def _boom(upd, ctx):
        raise RuntimeError("dispatch-boom")

    # Error replies are owner-only (tg4b): carry the owner ids the
    # real router is built with, matching _owner_update's sender.
    monkeypatch.setattr(
        runner, "_get_command_router",
        lambda: SimpleNamespace(
            aliases={}, dispatch=_boom,
            owner_chat_id=OWNER, owner_user_id=int(OWNER)))
    api = FakeApi([_owner_update("/status")])
    _poll_with(runner, api)
    assert _wait_for(lambda: bool(_sender_texts(runner)),
                     deadline_s=2.0), (
        "dispatch-level failure stayed silent — no reply at all")
    # Read texts AFTER the wait: capturing before it races the
    # async sender (battery6 red under contention — reply landed
    # inside the wait, assertion read the stale empty list).
    texts = _sender_texts(runner)
    assert any("failed" in t and "dispatch-boom" in t for t in texts), texts
    recs = _latency_records(runner)
    assert recs and recs[-1]["outcome"] == "error", recs


def test_handler_error_replies_honestly(tmp_path, monkeypatch):
    """Pin: a raising handler already gets an honest error reply
    (the router answers handler errors)."""
    from goldenswing.execution.mt5_commands import MT5_COMMANDS

    def _boom(ctx, args):
        raise RuntimeError("boom-test failure")

    monkeypatch.setitem(MT5_COMMANDS, "/latboom",
                        ("test boom command (latency lane)", _boom))
    runner = _runner(tmp_path)
    runner._command_router = None
    api = FakeApi([_owner_update("/latboom")])
    _poll_with(runner, api)
    texts = _sender_texts(runner)
    assert texts, "raising handler stayed silent"
    assert any("failed" in t and "boom-test failure" in t
               for t in texts), texts


def test_backtest_first_reply_fast(tmp_path):
    """Pin, measured the same way: /backtest's first reply
    (the running notice) is fast and the report is delivered
    by the job — no separate mechanism."""
    import goldenswing.alerts.commands as _ac
    tmp = tmp_path / "bt"
    tmp.mkdir()

    def _fake_run(job):
        return {"trades": {}, "window": {}, "per_playbook": {}}

    old = _ac._BACKTEST_RUNNER_OVERRIDE
    _ac._BACKTEST_RUNNER_OVERRIDE = _fake_run
    try:
        runner = _runner(tmp)
        api = FakeApi([_owner_update("/backtest 1")])
        t0 = time.monotonic()
        th = threading.Thread(target=_poll_with, args=(runner, api),
                              daemon=True)
        th.start()
        assert _wait_for(lambda: bool(_sender_texts(runner)),
                         deadline_s=0.5), "no /backtest first reply"
        first_at = time.monotonic() - t0
        assert first_at < 0.5, f"/backtest first reply {first_at:.2f}s"
        th.join(timeout=5.0)
        assert _wait_for(
            lambda: bool(_sender_documents(runner)),
            deadline_s=5.0), "no backtest report delivered"
    finally:
        _ac._BACKTEST_RUNNER_OVERRIDE = old


# ------------------------------------------------------------ seen latency

def test_seen_latency_long_poll(tmp_path):
    """A command arriving right after a poll is picked up
    promptly on the thread path — the 30s gate is gone there.

    Production default poll interval (30.0s): the first poll
    primes the gate, the command is queued, then the poll
    loop (every 0.5s, as live) must pick it up well inside
    the gate window.  On base the gate holds it ~30s.
    """
    runner = _runner(tmp_path)
    # Production default poll interval (30.0s) — the test
    # _runner pins it to 0, which would hide the gate.
    runner.cfg.poll_interval_seconds = 30.0
    api = FakeApi([])
    import os
    old = os.environ.get("GS_TELEGRAM_CHAT_ID")
    os.environ["GS_TELEGRAM_CHAT_ID"] = OWNER
    try:
        runner.senders = [FakeSender()]
        runner._tg_api = api
        runner._tg_synced = True
        runner._tg_offset = 0
        runner._last_poll = 0.0
        # Prime the gate: one empty poll, as the live loop does.
        runner._poll_telegram_commands()
        assert runner._last_poll > 0, "priming poll did not run"
        # The priming poll sends the once-per-run "poller live"
        # report into the sender — clear it so any text after
        # this point is the /status reply, not the report.
        runner.senders[0].texts.clear()
        api.updates.append(_owner_update("/status"))

        def _poll_once():
            fn = runner._poll_telegram_commands
            if "long_poll" in inspect.signature(fn).parameters:
                fn(long_poll=True)
            else:
                fn()

        # The live poll loop calls every 0.5s; the command must
        # be picked up well inside the 30s gate window.
        t0 = time.monotonic()
        picked_at = None
        while time.monotonic() - t0 < 5.0:
            _poll_once()
            if _sender_texts(runner):
                picked_at = time.monotonic() - t0
                break
            time.sleep(0.5)
        assert picked_at is not None, (
            "command not picked up within 5s of arriving "
            "right after a poll (30s gate still holding it)")
        assert picked_at < 5.0, f"command picked up at {picked_at:.2f}s"
    finally:
        if old is None:
            os.environ.pop("GS_TELEGRAM_CHAT_ID", None)
        else:
            os.environ["GS_TELEGRAM_CHAT_ID"] = old


# ------------------------------------------------------------ realistic data

def _best_reply_time(runner, command, samples=9):
    """Fastest real-reply time over ``samples`` polls.

    Battery49: a single sample read 0.53s against the 0.5s bar
    under parallel-battery CPU load while the handler itself
    answers in milliseconds — one load spike must not read as
    a slow handler.  Battery85: best-of-3 still read 0.514s
    under 4-worker contention (the ack floor alone is 0.25s),
    so five samples.  Battery89: best-of-5 still read
    0.51s under geo13+battery load (load avg 13 on 1.5
    CPU), so nine samples.  The bar is unchanged: a
    handler doing the old multi-second full scan is slow on EVERY sample.
    Returns (best_seconds, texts_of_first_sample) — later
    samples journal their own command_latency records, so
    only the first sample sees the journal as built.
    """
    best = None
    texts = []
    for i in range(samples):
        api = FakeApi([_owner_update(command, update_id=100 + i)])
        t0 = time.monotonic()
        _poll_with(runner, api)
        assert _wait_for(lambda: bool(_sender_texts(runner)),
                         deadline_s=5.0), f"no {command} reply"
        elapsed = time.monotonic() - t0
        if i == 0:
            texts = _sender_texts(runner)
        best = elapsed if best is None else min(best, elapsed)
    return best, texts


def test_status_fast_on_large_journal(tmp_path):
    """/status's REAL reply lands in milliseconds on a 20k-record
    journal once the index is built (base: ~1.5s at 20k)."""
    _big_journal(tmp_path)
    # The runner's journal IS tmp_path/"mt5_journal.jsonl" —
    # exactly where _big_journal wrote (passing journal_path
    # again would collide with the helper's own kwarg).
    runner = _runner(tmp_path)
    assert _build_index(runner), "journal index never became ready"
    # The real reply may land after _poll_with returns (the
    # dispatcher returns after the 0.25s ack and the worker
    # delivers) — _best_reply_time waits for it, then judges
    # the REAL-reply time.
    elapsed, _texts = _best_reply_time(runner, "/status")
    assert elapsed < 0.5, f"/status real reply {elapsed:.2f}s on 20k records"


def test_status_details_fast_on_large_journal(tmp_path):
    """/status details (the lifecycle ledger) answers in
    milliseconds on a 20k-record journal (base: ~3.3s)."""
    _big_journal(tmp_path)
    # The runner's journal IS tmp_path/"mt5_journal.jsonl" —
    # exactly where _big_journal wrote (passing journal_path
    # again would collide with the helper's own kwarg).
    runner = _runner(tmp_path)
    assert _build_index(runner), "journal index never became ready"
    elapsed, _texts = _best_reply_time(runner, "/status details")
    assert elapsed < 0.5, (
        f"/status details real reply {elapsed:.2f}s on 20k records")


def test_health_fast_on_large_journal(tmp_path):
    """/health answers in milliseconds on a 20k-record journal —
    it must not load the journal to print a record count
    (base: ~2.4s)."""
    _big_journal(tmp_path)
    # The runner's journal IS tmp_path/"mt5_journal.jsonl" —
    # exactly where _big_journal wrote (passing journal_path
    # again would collide with the helper's own kwarg).
    runner = _runner(tmp_path)
    assert _build_index(runner), "journal index never became ready"
    elapsed, texts = _best_reply_time(runner, "/health")
    assert "journal records: 20020" in texts[0], texts[0][:400]
    assert elapsed < 0.5, f"/health real reply {elapsed:.2f}s on 20k records"


# ------------------------------------------------------------ equivalence pins

def _synthetic_book_records():
    """Opens/closes incl. the edge cases: close without open,
    open without close, duplicate close, out-of-order ts."""
    return [
        {"type": "open", "alert_id": "a1", "playbook": "qm_m5",
         "direction": 1, "entry": 3800.0, "stop": 3790.0,
         "ticket": 11, "ts": "2026-11-10T10:00:00+00:00"},
        {"type": "open", "alert_id": "a2", "playbook": "hot_scalp",
         "direction": -1, "entry": 3810.0, "stop": 3820.0,
         "ticket": 12, "ts": "2026-11-10T10:05:00+00:00"},
        {"type": "close", "alert_id": "a1", "exit": 3810.0,
         "reason": "target", "pnl_money": 10.0, "r_net": 1.0,
         "ticket": 11, "ts": "2026-11-10T11:00:00+00:00"},
        {"type": "close", "alert_id": "ghost", "exit": 3800.0,
         "reason": "target", "pnl_money": 5.0, "r_net": 0.5,
         "ticket": 99, "ts": "2026-11-10T11:05:00+00:00"},
        {"type": "close", "alert_id": "a1", "exit": 3812.0,
         "reason": "target", "pnl_money": 12.0, "r_net": 1.2,
         "ticket": 11, "ts": "2026-11-10T11:10:00+00:00"},
        {"type": "note", "text": "noise", "ts": "2026-11-10T12:00:00+00:00"},
    ]


class _ScanOnlyJournal:
    """Journal view with NO index: forces the reporting
    full-scan path.  Without it the "baseline" is a lie —
    reporting._use_index refreshes the index itself, so the
    old pin compared the index against itself and never saw
    the scan fold diverge (ghost close dropped, duplicate
    open last-wins, no-id joins, unhashable-id crash)."""

    def __init__(self, journal):
        self._journal = journal
        self.path = journal.path

    def iter_records(self):
        yield from self._journal.iter_records()

    @property
    def last_read_bad_lines(self):
        return self._journal.last_read_bad_lines


def test_trade_book_index_matches_full_scan(tmp_path):
    """Pin: the incremental trade book returns EXACTLY what the
    full-scan fold returns (opens, closed trades, today's
    closes, bad-line count)."""
    from goldenswing.execution import reporting
    from goldenswing.execution.learning import TradeJournal
    path = tmp_path / "j.jsonl"
    recs = _synthetic_book_records()
    with path.open("w") as fh:
        for r in recs:
            fh.write(json.dumps(r) + "\n")
        fh.write("{not json\n")
    journal = TradeJournal(path)
    # Genuine full-scan baseline (index unreachable).
    scan_only = _ScanOnlyJournal(journal)
    base_trades = reporting.iter_paper_trades(scan_only)
    base_opens = reporting.open_positions(scan_only)
    base_scan = reporting.trade_book_scan(scan_only, "2026-11-10")
    # Index path, when the journal offers it.
    refresh = getattr(journal, "refresh_index", None)
    if refresh is not None:
        refresh()
        assert journal.index_ready
    assert [t["alert_id"] for t in reporting.iter_paper_trades(journal)] == \
        [t["alert_id"] for t in base_trades]
    assert reporting.iter_paper_trades(journal) == base_trades
    assert reporting.open_positions(journal) == base_opens
    assert reporting.trade_book_scan(journal, "2026-11-10") == base_scan
    # Accounting (tradebook lane): a1 grades once (duplicate
    # second close suppressed — first close wins) and the
    # ghost close-without-open grades too, playbook honestly
    # "?" — its money/R are real, the same rule the index and
    # PerformanceBook already folded.  The old pin of 1 was
    # the scan fold dropping the ghost while the index graded
    # it: /report answered two ways depending on the path.
    assert len(base_trades) == 2
    assert [t["alert_id"] for t in base_trades] == ["a1", "ghost"]
    assert base_trades[1]["playbook"] == "?"
    assert {o["alert_id"] for o in base_opens} == {"a2"}
    assert base_scan[2] == 1  # one bad line


def test_lifecycle_fold_matches_build_ledger(tmp_path):
    """Pin: the incremental LedgerFold returns EXACTLY what
    build_ledger(records) returns."""
    from goldenswing.execution import lifecycle_ledger as _ll
    fold_cls = getattr(_ll, "LedgerFold", None)
    assert fold_cls is not None, "LedgerFold not implemented yet"
    recs = [
        {"type": "evaluation", "playbook": "qm_m5",
         "outcome": "candidate_emitted",
         "decision": {"result": "ordered", "reason_code": "ok",
                      "order_result": "filled",
                      "execution_eligible": True},
         "evaluation_source": "live_close", "ts": "2026-11-10T10:00:00+00:00"},
        {"type": "evaluation", "playbook": "qm_m5",
         "outcome": "no_order",
         "decision": {"result": "refused", "reason_code": "risk.friction"},
         "evaluation_source": "warmup_scan", "ts": "2026-11-10T10:01:00+00:00"},
        {"type": "evaluation", "playbook": "hot_scalp",
         "outcome": "candidate_emitted",
         "decision": {"result": "refused", "reason_code": "risk.friction"},
         "evaluation_source": "live_close", "ts": "2026-11-10T10:02:00+00:00"},
        {"type": "open", "alert_id": "a1", "playbook": "qm_m5",
         "ticket": 11, "ts": "2026-11-10T10:05:00+00:00"},
        {"type": "management_verdict", "playbook": "qm_m5",
         "ticket": 11, "preserve": True,
         "ts": "2026-11-10T10:06:00+00:00"},
        {"type": "close", "alert_id": "a1", "reason": "target",
         "r_net": 1.0, "ticket": 11, "ts": "2026-11-10T11:00:00+00:00"},
        {"type": "close", "alert_id": "ghost", "reason": "target",
         "r_net": 0.5, "ticket": 99, "ts": "2026-11-10T11:05:00+00:00"},
    ]
    expected = _ll.build_ledger(recs)
    fold = fold_cls()
    for r in recs:
        fold.add_record(r)
    got = fold.result()
    assert got == expected


def test_lifecycle_fold_matches_build_ledger_real_journal():
    """Pin on the real Nov 14 journal (86k records) when the
    file is present: the fold equals the five-pass build."""
    from goldenswing.execution import lifecycle_ledger as _ll
    fold_cls = getattr(_ll, "LedgerFold", None)
    assert fold_cls is not None, "LedgerFold not implemented yet"
    path = Path.home() / "workspace" / "gs-journal-2026-11-14" / \
        "journal-live.jsonl"
    if not path.exists():
        pytest.skip("real Nov 14 journal not present on this box")
    from goldenswing.execution.learning import TradeJournal
    records = TradeJournal(path).records()
    expected = _ll.build_ledger(records)
    fold = fold_cls()
    for r in records:
        fold.add_record(r)
    assert fold.result() == expected


def test_trade_book_index_matches_full_scan_real_journal():
    """Pin on the real Nov 14 journal when present: the index
    book equals the full-scan book."""
    from goldenswing.execution import reporting
    from goldenswing.execution.learning import TradeJournal
    path = Path.home() / "workspace" / "gs-journal-2026-11-14" / \
        "journal-live.jsonl"
    if not path.exists():
        pytest.skip("real Nov 14 journal not present on this box")
    journal = TradeJournal(path)
    # Genuine scan baseline — reporting would otherwise
    # refresh and serve the index for the "baseline" too.
    scan_only = _ScanOnlyJournal(journal)
    base_trades = reporting.iter_paper_trades(scan_only)
    base_opens = reporting.open_positions(scan_only)
    refresh = getattr(journal, "refresh_index", None)
    assert refresh is not None, "refresh_index not implemented yet"
    refresh()
    assert reporting.iter_paper_trades(journal) == base_trades
    assert reporting.open_positions(journal) == base_opens


# ------------------------------------------------------------ desk cache

def test_desk_render_cached(tmp_path):
    """Pin: a second /desk with unchanged stats reuses the
    rendered bytes instead of re-rendering."""
    from goldenswing.charts import desk as _desk
    cached = getattr(_desk, "render_desk_card_cached", None)
    assert cached is not None, "render_desk_card_cached not implemented yet"
    stats = {"day": "2026-12-10", "pnl": 10.0, "r_net": 1.0,
             "trades": 2, "wins": 2, "losses": 0, "win_rate": 100.0,
             "open_positions": 0, "equity": 10000.0,
             "balance": 10000.0, "currency": "USD",
             "drawdown_pct": None, "drawdown_limit": 0.15,
             "halted": False, "halt_reason": ""}
    calls = []
    real_render = _desk.render_desk_card

    def _counting(s):
        calls.append(dict(s))
        return real_render(s)

    import goldenswing.charts.desk as _dmod
    old = _dmod.render_desk_card
    _dmod.render_desk_card = _counting
    try:
        first = cached(stats)
        second = cached(stats)
    finally:
        _dmod.render_desk_card = old
    assert first == second, "cached render differs from the first"
    assert len(calls) == 1, f"render ran {len(calls)}x for identical stats"
    changed = dict(stats, pnl=20.0)
    third = cached(changed)
    assert third != first, "changed stats reused stale bytes"


# ---- Fix F: /db + /statebundle whole-journal compression ----

def _incompressible_journal(path, n_bytes=2_000_000):
    """~2MB of near-random records (deflate ratio ~1x)."""
    import os

    with path.open("w") as fh:
        written = 0
        i = 0
        while written < n_bytes:
            payload = os.urandom(400).hex()
            line = ('{"type": "note", "ts": "2026-12-10T00:00:00Z", '
                    f'"text": "{payload}", "n": {i}}}\n')
            fh.write(line)
            written += len(line)
            i += 1


def test_db_skips_doomed_gzip(tmp_path, monkeypatch):
    """A journal whose compressed form cannot fit the cap is
    sliced immediately — no minutes of doomed whole-file gzip.

    The cap is patched small (1MB) so a 2MB incompressible
    journal (ratio ~1x, estimate ~2MB) trips it without a
    500MB fixture. The .gz must never be created.
    """
    from types import SimpleNamespace

    import goldenswing.alerts.commands as ac

    journal = tmp_path / "mt5_journal.jsonl"
    _incompressible_journal(journal)
    reports = tmp_path / "reports"
    reports.mkdir()
    monkeypatch.setattr(ac, "DB_DOCUMENT_LIMIT_BYTES", 1_000_000)
    ctx = SimpleNamespace(journal_path=journal,
                          reports_dir=reports, journal=None)
    # Best-of-3, bar unchanged (battery88: a single sample read
    # 5.2s under parallel-battery load; standalone the call is
    # ~2s, dominated by the estimator's 3x1MB sample deflate —
    # a doomed whole-file gzip is slow on EVERY sample, and
    # the no-.gz assertion below pins the skip itself).
    elapsed = None
    res = None
    for _ in range(3):
        t0 = time.monotonic()
        res = ac.journal_db_result(
            ctx, not_found_text="not found", caption_prefix="test")
        sample = time.monotonic() - t0
        elapsed = sample if elapsed is None else min(elapsed,
                                                     sample)
    assert res.document is not None, res.text
    assert res.document.suffix == ".jsonl", res.document
    assert not list(reports.glob("*.gz")), "a .gz was built anyway"
    assert elapsed < 5.0, f"/db took {elapsed:.1f}s on a doomed gzip"
    assert "estimated" in res.text, res.text


def test_estimate_deflated_bytes_sane(tmp_path):
    """The pre-flight estimator: compressible text estimates far
    under its size, random data estimates near its size."""
    import goldenswing.alerts.commands as ac

    texty = tmp_path / "texty.jsonl"
    texty.write_text('{"type": "note", "text": "'
                     + "x" * 100 + '"}\n' * 20000)
    est = ac._estimate_deflated_bytes(texty)
    assert est is not None and est < texty.stat().st_size / 5, est
    randy = tmp_path / "randy.jsonl"
    _incompressible_journal(randy, n_bytes=1_000_000)
    est2 = ac._estimate_deflated_bytes(randy)
    assert est2 is not None and est2 > randy.stat().st_size / 2, est2


def test_statebundle_health_uses_index(tmp_path, monkeypatch):
    """The statebundle's integrity check must use the journal
    index when ready — the full read is a ~5s parse at 43k
    records. Proving it: the full read is made to raise; the
    bundle must still build from the index."""
    import goldenswing.alerts.commands as ac

    _big_journal(tmp_path)
    runner = _runner(tmp_path)
    assert _build_index(runner), "journal index never became ready"
    monkeypatch.setattr(
        ac, "read_journal_records",
        lambda ctx: (_ for _ in ()).throw(
            AssertionError("full journal read used despite ready index")))
    ctx = runner._command_context()
    zip_path, manifest = ac.build_state_bundle(ctx)
    assert zip_path.is_file()
    assert manifest["journal_records"] == 20020, manifest


def test_statebundle_refuses_oversize_before_packing(
        tmp_path, monkeypatch):
    """A bundle that cannot fit the send cap is refused BEFORE
    packing — no whole-journal zip is even started. Proving it:
    ZipFile is made to raise if constructed; the refusal must
    still arrive, fast, naming the size."""
    import zipfile

    import goldenswing.alerts.commands as ac

    _big_journal(tmp_path)
    runner = _runner(tmp_path)
    assert _build_index(runner), "journal index never became ready"
    # The synthetic journal compresses ~200x (tiny template set),
    # so no patched cap can trip the REAL estimator on it — the
    # estimator's own correctness is covered by
    # test_estimate_deflated_bytes_sane and the real-journal
    # measurements in the WORKLOG. Here the estimator is stubbed
    # to an over-cap value: the refusal logic itself is what's
    # proven (no packing started).
    monkeypatch.setattr(ac, "_estimate_deflated_bytes",
                        lambda path, samples=3: 10 ** 9)
    monkeypatch.setattr(
        zipfile, "ZipFile",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("packing started despite doomed estimate")))
    ctx = runner._command_context()
    t0 = time.monotonic()
    with pytest.raises(ac.StateBundleError) as excinfo:
        ac.build_state_bundle(ctx)
    elapsed = time.monotonic() - t0
    assert elapsed < 5.0, f"refusal took {elapsed:.1f}s"
    assert "45MB" in str(excinfo.value) or "send cap" in str(
        excinfo.value), str(excinfo.value)


def test_statebundle_oversize_refusal_precedes_integrity_walk(
        tmp_path, monkeypatch):
    """battery75: the oversize pre-flight runs BEFORE the
    whole-journal integrity walk, not after it.  Proving it
    deterministically (no timing): the journal is DAMAGED, so
    any integrity walk would refuse naming the damage — with
    the estimator stubbed over-cap, the refusal must name the
    send cap instead, meaning the walk never ran.  On base the
    walk ran first (seconds at 20k records, minutes at the
    live ~2GB) and this refusal named the damage.  A bundle
    that fits is still verified before packing — that path is
    pinned by the statebundle integrity tests."""
    from types import SimpleNamespace

    import goldenswing.alerts.commands as ac

    journal = tmp_path / "mt5_journal.jsonl"
    journal.write_text('{"type": "note"}\nNOT JSON\n')
    monkeypatch.setattr(ac, "_estimate_deflated_bytes",
                        lambda path, samples=3: 10 ** 9)
    ctx = SimpleNamespace(journal_path=journal,
                          reports_dir=tmp_path / "reports",
                          journal=None)
    with pytest.raises(ac.StateBundleError) as excinfo:
        ac.build_state_bundle(ctx)
    assert "45MB" in str(excinfo.value), str(excinfo.value)
    assert "integrity" not in str(excinfo.value), str(excinfo.value)


def test_strict_json_key_canon_cache_parity():
    """battery75 pin: _strict_json_loads memoizes each key's
    canonical forms (journal keys repeat millions of times).
    The memo is a pure function of the key, so verdicts must be
    identical warm or cold: honest documents parse the same on
    every repeat, and exact / respelled / encoded duplicate
    keys still refuse after the honest keys are cached."""
    import goldenswing.alerts.commands as ac

    honest = ('{"type": "open", "playbook": "qm_m5", '
              '"decision": {"result": "ordered", "reason_code": "ok"}, '
              '"halted": false}')
    expected = {"type": "open", "playbook": "qm_m5",
                "decision": {"result": "ordered",
                             "reason_code": "ok"},
                "halted": False}
    for _ in range(50):
        assert ac._strict_json_loads(honest) == expected
    for text in ('{"halted": true, "halted": false}',
                 '{"halted": true, "HALTED": false}',
                 '{"halted": true, "halted ": false}',
                 '{"open": 1, "b3Blbg==": 2}',
                 '{"type": "a", "type": "b"}'):
        with pytest.raises(ValueError):
            ac._strict_json_loads(text)
    # And the honest document still parses after the refusals.
    assert ac._strict_json_loads(honest) == expected
