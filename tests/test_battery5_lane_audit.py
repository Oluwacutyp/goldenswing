"""Battery5 audit: FakeMT5 bars must sit on the TF grid.

Battery5 red: test_second_warmup_resumes_from_cache — the fake
anchored its newest bar to raw ``time.time()``, so every elapsed
second minted a new "H1 bar" and the warmup-cache delta merge grew
the frame 1999 -> 2000 whenever the second warm_one crossed a
second boundary. Real MT5 bars open on the TF grid; the fake now
floors to it. Product merge behaviour was correct.
"""
import time

from mt5_fakes import FakeMT5

from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig


def test_fake_bars_on_tf_grid_and_stable_across_seconds():
    fake = FakeMT5(tick_script=[(2000.0, 2000.30, 0)])
    a = fake.copy_rates_from_pos("XAUUSD", FakeMT5.TIMEFRAME_H1, 0, 50)
    assert all(int(t) % 3600 == 0 for t in a["time"])
    time.sleep(1.2)
    b = fake.copy_rates_from_pos("XAUUSD", FakeMT5.TIMEFRAME_H1, 0, 50)
    assert list(a["time"]) == list(b["time"])


def test_second_warmup_same_frame_after_sleep(tmp_path):
    feed = MT5Feed(
        MT5FeedConfig(tick_interval=0.001,
                      warmup_cache_dir=str(tmp_path / "cache")),
        mt5_module=FakeMT5(tick_script=[(2000.0, 2000.30, 0)]))
    frame1 = feed.warm_one("H1")
    time.sleep(1.2)
    frame2 = feed.warm_one("H1")
    assert len(frame2) == len(frame1)
    assert frame2.index[-1] == frame1.index[-1]
