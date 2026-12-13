"""Cold-start lane audit: build_context vectorized windows must
match the original per-bar swing/FVG rescans exactly."""
import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.market_maker import build_context
from goldenswing.playbooks.owner_method import fvg_zones, swings


def _frame(n, start, minutes, seed, corrupt=False):
    rng = np.random.default_rng(seed)
    close = 4300.0 + np.cumsum(rng.normal(0, 3.0, n))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + np.abs(rng.normal(0, 1.5, n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0, 1.5, n))
    if corrupt and n > 60:
        high[30] = np.nan
        low[40] = np.inf
        close[50] = -1.0
    times = pd.date_range(start, periods=n,
                          freq=f"{minutes}min", tz="UTC")
    return pd.DataFrame({"time": times, "open": open_, "high": high,
                         "low": low, "close": close})


def _reference_key_mid(m15, h4):
    """Original build_context keylevel/dealing-mid loops verbatim."""
    h = h4["high"].to_numpy(float)
    lo = h4["low"].to_numpy(float)
    c = h4["close"].to_numpy(float)
    atr4 = atr_series(h, lo, c)
    sw = swings(h, lo)
    fvgs = fvg_zones(h4)
    price = m15["close"].to_numpy(float)
    end = (h4["time"] + pd.Timedelta(minutes=240)).to_numpy()
    q = (m15["time"] + pd.Timedelta(minutes=15)).to_numpy()
    key = np.zeros(len(m15), dtype=bool)
    mid4 = np.full(len(h4), np.nan)
    for k in range(len(h4)):
        hi = [p for (i, p, kd) in sw if k - 60 <= i and i + 2 <= k
              and kd > 0]
        lw = [p for (i, p, kd) in sw if k - 60 <= i and i + 2 <= k
              and kd < 0]
        if hi and lw:
            mid4[k] = (max(hi) + min(lw)) / 2
    for n in range(len(m15)):
        k = np.searchsorted(end, q[n], side="right") - 1
        if k < 0 or not np.isfinite(atr4[k]) or atr4[k] <= 0:
            continue
        tol = 0.25 * atr4[k]
        levels = [p for (i, p, _) in sw if k - 60 <= i and i + 2 <= k]
        if any(abs(price[n] - p) <= tol for p in levels):
            key[n] = True
            continue
        for (i, d, zlo, zhi) in fvgs:
            if i > k or i < k - 60:
                continue
            seg = slice(i + 1, k + 1)
            filled = (lo[seg] <= zlo).any() if d > 0 else \
                (h[seg] >= zhi).any()
            if not filled and zlo - tol <= price[n] <= zhi + tol:
                key[n] = True
                break
    return key, mid4


def _check(m15, m5, h1, h4):
    ctx = build_context(m15, m5, h1, h4)
    key, mid4 = _reference_key_mid(m15, h4)
    assert (ctx.keylevel == key).all()
    # dealing_mid is mid4 as-of mapped; compare finite pattern
    # against the reference mid at each bar's H4 bar.
    end = (h4["time"] + pd.Timedelta(minutes=240)).to_numpy()
    q = (m15["time"] + pd.Timedelta(minutes=15)).to_numpy()
    k_of_n = np.searchsorted(end, q, side="right") - 1
    for n, k in enumerate(k_of_n):
        if k < 0:
            assert not np.isfinite(ctx.dealing_mid[n])
        else:
            a, b = ctx.dealing_mid[n], mid4[k]
            assert (not np.isfinite(a) and not np.isfinite(b)) \
                or a == b


def test_build_context_matches_reference_clean():
    m15 = _frame(900, "2026-01-05", 15, 1)
    m5 = _frame(2700, "2026-01-05", 5, 2)
    h1 = _frame(300, "2026-01-05", 60, 3)
    h4 = _frame(200, "2026-01-01", 240, 4)
    _check(m15, m5, h1, h4)


def test_build_context_matches_reference_corrupt_and_flat():
    m15 = _frame(900, "2026-01-05", 15, 5, corrupt=True)
    m5 = _frame(2700, "2026-01-05", 5, 6, corrupt=True)
    h1 = _frame(300, "2026-01-05", 60, 7, corrupt=True)
    h4 = _frame(200, "2026-01-01", 240, 8, corrupt=True)
    _check(m15, m5, h1, h4)
    flat = {c: 4300.0 for c in ("open", "high", "low", "close")}
    _check(m15.assign(**flat), m5, h1, h4.assign(**flat))


def test_build_context_tiny_and_empty_h4():
    m15 = _frame(40, "2026-01-05", 15, 9)
    m5 = _frame(120, "2026-01-05", 5, 10)
    h1 = _frame(20, "2026-01-05", 60, 11)
    h4 = _frame(10, "2026-01-01", 240, 12)
    _check(m15, m5, h1, h4)
    ctx = build_context(m15, m5, h1, h4.iloc[:0])
    assert not ctx.keylevel.any()
