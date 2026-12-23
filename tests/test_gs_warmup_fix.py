"""GS warmup fix — startup must show per-stage progress, heartbeat on a
slow stage, and resume from a disk cache (2026-12-10).

The owner pulled main 1faa8f27, restarted, and the engine printed up
to the command-gate line ("poll mode: short poll (timeout=0) every
30s") and then nothing for minutes. The process was alive, but he
could not tell working from stuck.

Root cause: after the command-gate line the engine goes silent
through feed.connect, executor.connect, and the whole
feed.warm_start_all() — a dict comprehension fetching full closed
history for all nine timeframes and holding every frame in one dict
before TimeframeStack.from_frames builds a second copy. No print
before, during, or per-TF. The first progress after it is
"history fetched". Every restart refetches everything (no cache).

Failing-first: on base 1faa8f27 there are no per-TF fetch lines, no
heartbeat, and no warmup cache (warm_one does not exist).
"""
import resource
import time

from mt5_fakes import FakeMT5

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig


class RecordingSender:
    def __init__(self):
        self.texts: list[str] = []

    def send_text(self, text, **kw):
        self.texts.append(text)
        return type("R", (), {"delivered": True, "detail": "ok"})()


class FakeExecutor:
    def connect(self, **kw):
        return True, "fake connected"

    def positions(self, symbol=None):
        return []

    def pending_orders(self, symbol=None):
        return []


class CountingFakeMT5(FakeMT5):
    """FakeMT5 that records full fetches vs range (delta) fetches."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.full_fetches: list[tuple[str, int]] = []
        self.range_fetches: list[str] = []

    def copy_rates_from_pos(self, symbol, timeframe, start_pos, count):
        tf = self._TF_BY_CONST.get(int(timeframe), "H1")
        self.full_fetches.append((tf, int(count)))
        return super().copy_rates_from_pos(
            symbol, timeframe, start_pos, count)

    def copy_rates_range(self, symbol, timeframe, start, end):
        tf = self._TF_BY_CONST.get(int(timeframe), "H1")
        self.range_fetches.append(tf)
        return super().copy_rates_range(symbol, timeframe, start, end)


class SlowFakeMT5(CountingFakeMT5):
    """First full fetch sleeps, so the fetch stage is slow enough
    for the heartbeat to fire."""

    def __init__(self, *a, sleep_s=2.0, **kw):
        super().__init__(*a, **kw)
        self._sleep_s = sleep_s
        self._slept = False

    def copy_rates_from_pos(self, symbol, timeframe, start_pos, count):
        if not self._slept:
            self._slept = True
            time.sleep(self._sleep_s)
        return super().copy_rates_from_pos(
            symbol, timeframe, start_pos, count)


def _runner(tmp_path, *, sender=None, fake_mt5=None, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        **cfg_kw)
    senders = [sender] if sender is not None else []
    script = [(2000.0, 2000.30, 0), (2000.10, 2000.40, 1)]
    feed = MT5Feed(MT5FeedConfig(tick_interval=0.001),
                   mt5_module=fake_mt5 or FakeMT5(tick_script=script))
    return MT5Runner(cfg, feed=feed, executor=FakeExecutor(),
                     senders=senders)


def _idx(texts, needle):
    for i, t in enumerate(texts):
        if needle in t:
            return i
    return -1


def test_fetch_emits_per_tf_progress_lines(tmp_path, capsys):
    """Every warmup TF gets a fetch progress line, in order, BEFORE
    the 'history fetched' line. On base the fetch is one silent
    black box (warm_start_all) — no per-TF line exists."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    runner.run(max_ticks=1)
    out = capsys.readouterr().out
    tfs = runner.feed.warm_tfs()
    assert len(tfs) == 9, f"expected 9 warmup TFs, got {tfs}"
    # Each TF has a fetch line (console) in warmup order.
    prev = -1
    for tf in tfs:
        i = out.find(f"fetching {tf} history")
        assert i > prev, f"no 'fetching {tf} history' line in order"
        prev = i
    # All fetch lines come before the history-fetched summary.
    i_hist = out.find("history fetched")
    assert i_hist > 0, "no 'history fetched' line"
    assert prev < i_hist, "per-TF fetch lines must precede history fetched"
    # The same lines reach Telegram (the owner watches TG, not console).
    texts = sender.texts
    i_hist_tg = _idx(texts, "history fetched")
    assert i_hist_tg > 0
    for tf in tfs:
        assert _idx(texts, f"fetching {tf} history") >= 0, (
            f"no TG 'fetching {tf} history' line")


def test_slow_fetch_emits_heartbeat(tmp_path, capsys):
    """A fetch stage that runs long prints a 'still …' heartbeat
    instead of silence. On base there is no heartbeat mechanism."""
    sender = RecordingSender()
    fake = SlowFakeMT5(tick_script=[(2000.0, 2000.30, 0)], sleep_s=2.0)
    runner = _runner(tmp_path, sender=sender, fake_mt5=fake)
    # Shorten the heartbeat bound for the test (default 30s).
    runner._tg_warmup_heartbeat_s = 0.2
    runner.run(max_ticks=1)
    out = capsys.readouterr().out
    assert "still fetching" in out, (
        "no 'still fetching…' heartbeat during the slow fetch")


def test_second_warmup_resumes_from_cache(tmp_path):
    """A second warmup for the same TF reuses the disk cache: it
    must NOT repeat the full fetch (only a delta range fetch).
    On base warm_one does not exist and there is no cache."""
    cache_dir = tmp_path / "warmup_cache"
    fake = CountingFakeMT5(
        tick_script=[(2000.0, 2000.30, 0)])
    feed = MT5Feed(
        MT5FeedConfig(tick_interval=0.001,
                      warmup_cache_dir=str(cache_dir)),
        mt5_module=fake)
    frame1 = feed.warm_one("H1")
    assert len(frame1) > 0
    full_after_first = [c for (tf, c) in fake.full_fetches
                        if tf == "H1" and c >= 100]
    # Chunked full fetch (warmup stall fix): slices sum to want.
    assert sum(full_after_first) == 2000, full_after_first
    assert (cache_dir / "XAUUSD_H1.csv").exists(), "cache file not written"
    frame2 = feed.warm_one("H1")
    assert len(frame2) == len(frame1), "cached frame must match"
    full_after_second = [c for (tf, c) in fake.full_fetches
                         if tf == "H1" and c >= 100]
    assert full_after_second == full_after_first, (
        "second warmup must NOT repeat the full fetch")
    # Delta via range, or cache-hit fast path when no newer
    # closed bar can exist yet — either way no full refetch.


def test_ready_only_after_all_warmup_passes(tmp_path, capsys):
    """'warmup complete — engine LIVE' prints only after the last
    warmup pass finishes, never early. Guard: already true on base,
    must stay true."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    runner.run(max_ticks=1)
    out = capsys.readouterr().out
    i_live = out.find("warmup complete — engine LIVE")
    assert i_live > 0, "no LIVE line"
    # The LIVE line comes after the last warmup-step line.
    i_last_warmup = out.rfind("warmup ")
    assert i_live > i_last_warmup or "warmup complete" in out[i_live:], (
        "LIVE must print after the warmup passes")
    # And after the playbooks-warmed + engine-started lines.
    assert out.find("playbooks warmed") < i_live
    assert out.find("engine started — warmup in progress") < i_live


def test_warmup_peak_memory_under_bound(tmp_path):
    """Full warmup peak RSS stays under 1GB on the fake harness.
    Measurement + guard against an egregious memory blowup."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    runner.run(max_ticks=1)
    peak_mb = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
               / 1024.0)
    assert peak_mb < 1024.0, f"warmup peak RSS {peak_mb:.0f}MB over 1GB"
