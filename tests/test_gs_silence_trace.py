"""GS silence trace: the engine must never die silent, and its poll
health must arrive in a message the owner can see.

Regression: 2026-12-05 — owner pulled 8d1a7b1f, the "MT5 engine
started" ping arrived, but NO sole-poller startup message ever
arrived and commands stayed silent (fourth fix that did not change
the silence). Traced: the claim code itself works when it runs
(harness in gs-silence-trace-verify); the engine can die in the
UNGUARDED stretch between the startup try (which ends after the
ping) and the pump try (which starts at the claim) — a raise in the
post-ping warmup evaluations propagates out of run() to main(),
which has no try/except and no restart loop, so the process exits
with the ping as its last word. The claim's except path was also
Telegram-silent, _note_tg_failure could raise on a broken journal,
and no poll-health message ever arrived on a healthy engine.
"""
import pytest

from goldenswing.execution import sole_poller as _sole_poller
from goldenswing.execution.mt5_runner import MT5Runner
from tests.test_mt5_startup_progress import (
    RecordingSender,
)
from tests.test_mt5_startup_progress import (
    _runner as _startup_runner,
)
from tests.test_mt5_telegram_control import (
    FakeApi,
    FakeSender,
    _update_from,
)
from tests.test_mt5_telegram_control import (
    _runner as _control_runner,
)

GROUP = "-1004381594376"
OWNER_INT = 5478650254


def _texts(sender):
    return list(getattr(sender, "texts", []))


# ------------------------------------------------------- F1: the gap


def test_warmup_raise_after_ping_sends_failed_to_start(tmp_path,
                                                        monkeypatch):
    """A raise in the post-ping warmup evaluations must be announced
    in chat (like a startup failure), not die with the ping as the
    last word. On base run() raises and no FAILED message arrives."""
    sender = RecordingSender()
    runner = _startup_runner(tmp_path, sender=sender)
    monkeypatch.setattr(
        MT5Runner, "_run_qm_d1",
        lambda self, *a, **k: (_ for _ in ()).throw(
            RuntimeError("qm boom")))
    with pytest.raises(RuntimeError, match="qm boom"):
        runner.run(max_ticks=1)
    failed = [t for t in _texts(sender) if "FAILED to start" in t]
    assert len(failed) == 1, sender.texts
    assert "qm boom" in failed[0]
    # The ping still went out first.
    assert _texts(sender).index(
        next(t for t in sender.texts if "MT5 engine started" in t)) < \
        _texts(sender).index(failed[0])


# ------------------------------------------------------- F2: the claim


def test_claim_raise_still_sends_telegram_message(tmp_path, monkeypatch):
    """If claim_sole_poller() raises, the failure must reach Telegram,
    not just the journal + console. On base no message arrives."""
    runner = _control_runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]
    monkeypatch.setattr(
        _sole_poller, "claim_sole_poller",
        lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("powershell down")))
    runner._claim_getupdates_ownership()
    assert any("sole-poller" in t and "failed" in t.lower()
               for t in _texts(sender)), sender.texts


def test_code_version_raise_still_sends_claim_message(tmp_path, monkeypatch):
    """If _code_version() raises while the claim text is built,
    the claim message must still arrive (code "unknown"), not
    die inside the claim. (Was the OANDA-line seam; the engine
    no longer has one — live is MT5 only, owner 2026-12-05.)"""
    import goldenswing.execution.mt5_runner as _mr

    runner = _control_runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]
    monkeypatch.setattr(
        _mr, "_code_version",
        lambda: (_ for _ in ()).throw(RuntimeError("git boom")))
    # The real claim on Linux reports "Windows-only" — that is the
    # note; the point is the message ARRIVES despite the raise.
    runner._claim_getupdates_ownership()
    assert any(t.startswith("sole-poller:") for t in _texts(sender)), \
        sender.texts
    assert any("code: unknown" in t for t in _texts(sender)), \
        sender.texts
    assert all("OANDA" not in t for t in _texts(sender)), sender.texts


# ------------------------------------------------------- F3: the seam


def test_note_tg_failure_never_raises_on_broken_journal(tmp_path):
    """_note_tg_failure must never raise: every 'never raises'
    reporting seam depends on it. On base a raising journal kills
    the reporter."""
    runner = _control_runner(tmp_path)

    class _BrokenJournal:
        def log_note(self, *a, **k):
            raise RuntimeError("journal down")

    runner.journal = _BrokenJournal()
    # Must not raise; the console print is the fallback.
    runner._note_tg_failure("alert send failed: boom")


# ------------------------------------------------------- F4: poll health


def _poll_once(runner, api):
    runner._tg_api = api
    runner._tg_synced = True
    runner._tg_offset = 0
    runner._last_poll = 0.0
    runner._poll_telegram_commands()


def test_first_successful_poll_reports_live(tmp_path):
    """After the first poll completes, a poll-health message must
    arrive in chat (polls / updates / last-ok) — on base nothing
    arrives on a healthy engine, so a deaf poller looks identical
    to a live one."""
    runner = _control_runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]
    _poll_once(runner, FakeApi([]))
    assert any("command poller live" in t for t in _texts(sender)), \
        sender.texts
    # Exactly once per run: a second poll sends no duplicate.
    _poll_once(runner, FakeApi([]))
    assert sum(1 for t in _texts(sender)
               if "command poller live" in t) == 1


def test_first_failed_poll_names_the_error_at_once(tmp_path):
    """A failing first poll must name its error in chat immediately —
    on base the owner hears nothing until the 3-strike page (and
    nothing at all if the poller never runs)."""
    runner = _control_runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]

    class _FailingApi:
        def __call__(self, method, payload):
            return {"ok": False, "error_code": "transport",
                    "description": "transport failure: boom"}

    _poll_once(runner, _FailingApi())
    assert any("command poller" in t and "boom" in t
               for t in _texts(sender)), sender.texts


def test_first_poll_with_updates_sends_no_health_message(tmp_path):
    """The dry-or-failed rule, other side: a first poll that returns
    updates proves the channel live by answering them (or by the
    drain) — NO health message is owed, and the exact-text pins on
    first-poll replies (drain sends nothing; a command earns exactly
    its reply) must hold."""
    runner = _control_runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]
    upd = _update_from("/status", GROUP, OWNER_INT, update_id=7)
    _poll_once(runner, FakeApi([upd]))
    assert not any("command poller" in t for t in _texts(sender)), \
        sender.texts
    assert _texts(sender), "the /status reply itself must still land"


def test_closed_market_poll_still_answers_status(tmp_path):
    """With the market closed (no new ticks — the pump only idles),
    a queued /status must still be answered: polling rides on_idle,
    not on ticks. This is the guard that the poller does not depend
    on fresh ticks at all."""
    runner = _control_runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]
    upd = _update_from("/status", GROUP, OWNER_INT, update_id=7)
    _poll_once(runner, FakeApi([upd]))
    assert _texts(sender), "no reply landed for /status"
