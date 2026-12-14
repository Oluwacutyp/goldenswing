"""Startup-sim lane (2026-12-13): cold start / warmup on
realistic MT5-shaped frames (XAUUSDm, server UTC+3, weekend
gaps, forming bar, Friday-close stale tick).

Deaths found by simulation, fixed at cause:

1. Weekend restart: tick calibration must reject Friday's
   stale tick, and the old offset-0 fallback then stamped
   every warm bar +3h and rejected Monday's fresh ticks as
   3h-future — tick pump blind for 3 hours.  The offset a
   live run proved is now persisted beside the warmup
   cache and loaded provisionally; the first fresh tick
   confirms/overrides it (and recalibrates even with no
   persisted state, before the future-tick gate).
2. One TF the terminal cannot serve yet (copy_rates
   None/empty/raises while history syncs) killed the whole
   engine start; the runner's empty-TF recovery was
   unreachable because bars() raises.  warm_one now returns
   the empty frame (fresh cache served when present).
3. trend_impulse_pullback warmup re-derived every swing
   break/extreme/momentum read per scan bar: 86s warm +
   >90s family stage on realistic frames, pump blind for
   minutes.  Break candidates are precomputed once,
   newest-first (first sustained = the old walk's winner,
   parity-pinned below), with per-bar/momentum caches.
"""
import time
from types import SimpleNamespace

import numpy as np
import pandas as pd
from mt5_fakes import _RATES_DTYPE, FakeMT5

from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.trend_momentum import (
    MOMENTUM_SUSTAINED,
    PreparedFrame,
    _latest_impulse,
)

OFFSET = 3 * 3600


class ServerMT5(FakeMT5):
    """XAUUSDm on a UTC+3 server; tick age scriptable."""

    def __init__(self, *, tick_age_s=0, empty_tfs=(), none_tfs=(),
                 raise_tfs=(), **kw):
        super().__init__(symbols=["XAUUSDm"], base_price=4300.0,
                         server_offset_seconds=OFFSET, **kw)
        self.tick_age_s = tick_age_s
        self.empty_tfs = set(empty_tfs)
        self.none_tfs = set(none_tfs)
        self.raise_tfs = set(raise_tfs)

    def symbol_info_tick(self, symbol):
        t = int(time.time()) - self.tick_age_s + OFFSET
        return SimpleNamespace(bid=4300.0, ask=4300.24, time=t,
                               time_msc=t * 1000)

    def copy_rates_from_pos(self, symbol, timeframe, start_pos, count):
        tf = self._TF_BY_CONST.get(int(timeframe), "H1")
        if tf in self.raise_tfs:
            raise RuntimeError(f"terminal busy {tf}")
        if tf in self.none_tfs:
            return None
        if tf in self.empty_tfs:
            return np.array([], dtype=_RATES_DTYPE)
        return super().copy_rates_from_pos(
            symbol, timeframe, start_pos, count)


def _feed(fake, cache_dir=None):
    return MT5Feed(
        MT5FeedConfig(tick_interval=0.001,
                      warmup_cache_dir=str(cache_dir)
                      if cache_dir else None),
        mt5_module=fake)


def _prove_offset(feed, monkeypatch):
    """Live-stream advancement proof: two fresh ticks >=2s apart
    (offset proof design — a single snap is never persisted,
    a stale tick aged a multiple of 30min snaps cleanly wrong).
    Clock patched so fake tick stamps advance with wall time."""
    clock = [time.time()]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    feed.tick()
    clock[0] += 3.0
    tick = feed.tick()
    assert feed._offset_proven
    return tick


def test_weekend_restart_uses_persisted_offset(tmp_path, monkeypatch):
    # Friday live run: fresh tick proves +3h, warm persists it.
    feed = _feed(ServerMT5(), tmp_path)
    ok, _ = feed.connect()
    assert ok and feed._utc_offset_seconds == OFFSET
    assert feed._offset_source == "tick"
    _prove_offset(feed, monkeypatch)
    feed.warm_one("H1")
    assert (tmp_path / "mt5_utc_offset.json").exists()

    # Sunday restart: Friday's stale tick, same cache dir.
    fake = ServerMT5(tick_age_s=40 * 3600)
    feed2 = _feed(fake, tmp_path)
    ok, _ = feed2.connect()
    assert ok
    assert feed2._utc_offset_seconds == OFFSET
    assert feed2._offset_source == "persisted"
    h1 = feed2.warm_one("H1")
    assert len(h1) > 0
    # Stamps are true UTC, not server-naive (+3h shifted):
    # the last closed H1 open is within the last day, never
    # hours in the future.
    assert h1.index[-1] <= pd.Timestamp.now(tz="UTC")
    # Monday's fresh tick is accepted, not future-rejected,
    # and confirms the provisional offset.
    fake.tick_age_s = 0
    tick = _prove_offset(feed2, monkeypatch)
    assert tick is not None and tick["bid"] == 4300.0
    assert feed2._offset_source == "tick"
    assert feed2._utc_offset_seconds == OFFSET


def test_uncalibrated_start_recalibrates_on_fresh_tick(tmp_path, monkeypatch):
    # First-ever weekend start: no persisted state.
    fake = ServerMT5(tick_age_s=40 * 3600)
    feed = _feed(fake, tmp_path)
    ok, _ = feed.connect()
    assert ok and not feed._offset_calibrated
    fake.tick_age_s = 0
    tick = _prove_offset(feed, monkeypatch)
    assert tick is not None, "fresh tick future-rejected"
    assert feed._utc_offset_seconds == OFFSET
    assert feed._offset_source == "tick"


def test_persisted_offset_provenance_refused(tmp_path, monkeypatch):
    feed = _feed(ServerMT5(), tmp_path)
    feed.connect()
    _prove_offset(feed, monkeypatch)
    feed.warm_one("H1")
    # A different symbol's persisted offset is not ours.
    import json
    path = tmp_path / "mt5_utc_offset.json"
    meta = json.loads(path.read_text())
    meta["symbol"] = "EURUSD"
    path.write_text(json.dumps(meta))
    feed2 = _feed(ServerMT5(tick_age_s=40 * 3600), tmp_path)
    feed2.connect()
    assert not feed2._offset_calibrated


def test_warm_one_single_tf_failure_is_empty_not_death(tmp_path):
    for kw in ({"empty_tfs": {"M1"}}, {"none_tfs": {"M5"}},
               {"raise_tfs": {"H4"}}):
        feed = _feed(ServerMT5(**kw), tmp_path)
        ok, _ = feed.connect()
        assert ok
        tf = next(iter(next(iter(kw.values()))))
        frame = feed.warm_one(tf)
        assert len(frame) == 0
        assert list(frame.columns) == [
            "open", "high", "low", "close", "volume",
            "real_volume", "spread"]
        # Other TFs still warm.
        assert len(feed.warm_one("H1")) > 0


def _old_latest_impulse(prep, j):
    """The pre-lane walk, verbatim selection semantics."""
    best = None
    for d in (1, -1):
        highs = prep.swings_known(j, highs=True)
        lows = prep.swings_known(j, highs=False)
        swing_src = highs if d > 0 else lows
        origin_src = lows if d > 0 else highs
        for (p, level) in swing_src:
            start = p + prep.swing_n
            later = [q for (q, _v) in swing_src if q > p]
            stop = min(later) + prep.swing_n if later else j + 1
            stop = min(stop, j + 1)
            b = None
            for k in range(start, stop):
                if (prep.c[k] - level) * d > 0:
                    b = k
                    break
            if b is None:
                continue
            origins = [(q, v) for (q, v) in origin_src
                       if q + prep.swing_n <= b]
            if not origins:
                continue
            o_pos, o_price = origins[-1]
            seg = prep.h[b:j + 1] if d > 0 else prep.l[b:j + 1]
            fin = prep._finite_h if d > 0 else prep._finite_l
            n_fin = fin[j + 1] - fin[b]
            if n_fin == 0:
                continue
            if n_fin == len(seg):
                e = b + int(np.argmax(seg)) if d > 0 \
                    else b + int(np.argmin(seg))
            else:
                e = b + int(np.nanargmax(seg)) if d > 0 \
                    else b + int(np.nanargmin(seg))
            extreme = float(prep.h[e]) if d > 0 else float(prep.l[e])
            if (extreme - o_price) * d <= 0:
                continue
            cseg = prep.c[b:j + 1]
            n_fin_c = prep._finite_c[j + 1] - prep._finite_c[b]
            if n_fin_c == 0:
                continue
            if n_fin_c == len(cseg):
                e_c = b + int(np.argmax(cseg)) if d > 0 \
                    else b + int(np.argmin(cseg))
            else:
                e_c = b + int(np.nanargmax(cseg)) if d > 0 \
                    else b + int(np.nanargmin(cseg))
            mom = prep.momentum_at(e_c, d)
            if mom["state"] != MOMENTUM_SUSTAINED:
                continue
            cand = {"direction": d, "break_bar": int(b),
                    "break_level": float(level),
                    "origin_pos": int(o_pos),
                    "origin_price": float(o_price),
                    "extreme_bar": int(e),
                    "extreme_price": extreme,
                    "momentum_bar": int(e_c),
                    "leg": float(abs(extreme - o_price)),
                    "momentum_at_extreme": mom}
            if best is None or cand["break_bar"] > best["break_bar"]:
                best = cand
    return best


def _random_frame(n=1500, seed=7, corrupt=False):
    rng = np.random.default_rng(seed)
    closes = 4300.0 + np.cumsum(rng.normal(0, 3.0, n))
    opens = np.concatenate([[closes[0]], closes[:-1]])
    hi = np.maximum(opens, closes) + np.abs(rng.normal(0, 1.2, n))
    lo = np.minimum(opens, closes) - np.abs(rng.normal(0, 1.2, n))
    idx = pd.date_range("2026-01-01", periods=n, freq="4h", tz="UTC")
    idx.name = "_ts"
    frame = pd.DataFrame(
        {"open": opens, "high": hi, "low": lo, "close": closes},
        index=idx)
    if corrupt:
        frame.iloc[::97] = np.nan
    return frame


def test_latest_impulse_parity_with_old_walk():
    for corrupt in (False, True):
        frame = _random_frame(corrupt=corrupt)
        prep = PreparedFrame(frame)
        prep_old = PreparedFrame(frame)
        for j in range(0, prep.n, 13):
            assert _latest_impulse(prep, j) == \
                _old_latest_impulse(prep_old, j), (corrupt, j)
        # Cached read is identical and mutation-isolated.
        j = prep.n - 1
        first = _latest_impulse(prep, j)
        if first is not None:
            first["leg"] = -1.0
            first["momentum_at_extreme"]["state"] = "poisoned"
            again = _latest_impulse(prep, j)
            assert again["leg"] != -1.0
            assert again["momentum_at_extreme"]["state"] == \
                MOMENTUM_SUSTAINED


def test_momentum_cache_mutation_isolated():
    prep = PreparedFrame(_random_frame())
    mom = prep.momentum_at(500, 1)
    mom["state"] = "poisoned"
    assert prep.momentum_at(500, 1)["state"] != "poisoned"
