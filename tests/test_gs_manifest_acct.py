"""GS manifest stall — the manifest must not re-call the terminal for
leverage (2026-12-08).

The engine stalled at "journaling runtime manifest…" because
_journal_manifest called feed.account_state() — a live terminal call
made after the warm-start fetch, when the terminal is busiest — even
though run() had ALREADY fetched the account state at connect time
(mt5_runner.py:6646, `acct = feed.account_state()`).

THE FIX: _journal_manifest takes the connect-time acct and reads
leverage from it; the feed call is only a fallback when no acct is
supplied.

Failing-first: on base 7e78763, _journal_manifest takes no acct, so
the counting feed's account_state IS called even when the caller has
the acct in hand.
"""
import json

from tests.test_mt5_runner import FakeExecutor, _runner


class _CountingFeed:
    """A feed whose account_state counts calls. Raises if called when
    the test says it must not be."""

    def __init__(self, leverage=2000, *, fail=False):
        self.calls = 0
        self.leverage = leverage
        self.fail = fail

    def account_state(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("terminal busy")
        return {"leverage": self.leverage, "login": 1,
                "trade_mode": 0, "equity": 100.0}


def _manifest_record(tmp_path):
    path = tmp_path / "mt5_journal.jsonl"
    records = [json.loads(line) for line in
               path.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    manifests = [r for r in records if r.get("type") == "manifest"]
    assert manifests, "a manifest record must be journaled"
    return manifests[-1]


def test_manifest_uses_connect_time_acct_leverage(tmp_path):
    """With the connect-time acct passed, the manifest journals its
    leverage and never calls the feed (no second terminal round
    trip during startup)."""
    feed = _CountingFeed(leverage=2000)
    runner = _runner(tmp_path, feed=feed, executor=FakeExecutor())
    runner._run_id = "testmanifest"
    runner._journal_manifest({"leverage": 2000, "login": 1})
    assert feed.calls == 0, (
        "the manifest must not call the terminal when acct is given")
    assert _manifest_record(tmp_path)["leverage"] == 2000


def test_manifest_falls_back_to_feed_when_no_acct(tmp_path):
    """Without an acct, the manifest still reads leverage from the
    feed (fallback path unchanged)."""
    feed = _CountingFeed(leverage=500)
    runner = _runner(tmp_path, feed=feed, executor=FakeExecutor())
    runner._run_id = "testmanifest"
    runner._journal_manifest()
    assert feed.calls == 1
    assert _manifest_record(tmp_path)["leverage"] == 500


def test_manifest_survives_feed_failure_without_acct(tmp_path):
    """A failing feed must not sink the manifest: leverage journals
    as None and startup continues."""
    feed = _CountingFeed(fail=True)
    runner = _runner(tmp_path, feed=feed, executor=FakeExecutor())
    runner._run_id = "testmanifest"
    runner._journal_manifest()  # must not raise
    assert _manifest_record(tmp_path)["leverage"] is None


def test_manifest_skips_kelly_when_journal_large(tmp_path):
    """A large journal must not stall the manifest: the Kelly read
    is skipped, the cold-start fraction is journaled, and the
    manifest still completes (2026-12-08: the full journal read
    stalled startup at 'journaling runtime manifest…')."""
    import time
    # A journal over the 2MB bound: many filler lines.
    path = tmp_path / "mt5_journal.jsonl"
    filler = json.dumps({"type": "note", "text": "x" * 200}) + "\n"
    with path.open("w", encoding="utf-8") as fh:
        for _ in range(12000):
            fh.write(filler)
    assert path.stat().st_size > 2 * 1024 * 1024
    feed = _CountingFeed(leverage=2000)
    runner = _runner(tmp_path, feed=feed, executor=FakeExecutor())
    runner._run_id = "testmanifest"
    t0 = time.perf_counter()
    runner._journal_manifest({"leverage": 2000})
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0, (
        f"manifest must not stall on a large journal (took {elapsed:.1f}s)")
    rec = _manifest_record(tmp_path)
    assert rec["doctrine"]["risk_fraction_dynamic"] == 0.01
    assert rec["doctrine"]["kelly"]["manifest_kelly"] == (
        "skipped_large_journal")
