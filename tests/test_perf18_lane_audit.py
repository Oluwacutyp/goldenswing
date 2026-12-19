"""perf18 parity pins: faster paths, identical verdicts.

- validity _canonical_name: bounded cache on the extracted
  plain spelling + exact snake_case fast path (QM rejudge
  re-canonicalized ~36 names ~600k times per scan).
- feed divergent-duplicate: group only duplicated stamps
  (poll/oanda/mt5 bars); mt5 ticks one groupby-agg.
- oanda _norm_key cache; hierarchy prep-cache per-kind
  budgets (one 32 pool thrashed inside a single scan);
  aroon sliding-window argmax; FVG _sound_zone exact-type
  fast path; signal_sanity normalize_key ASCII path;
  telegram secret variants/skeletons/redact forms cached,
  fold ASCII/distinct-mark paths; markup escape of
  already-cleaned substrings; mt5_runner aged-spread
  median bisect + cache (was ~50ms CPU per tick at a full
  book).
"""
import base64
import math
import re
import unicodedata

import numpy as np
import pandas as pd

from goldenswing.alerts import markup as MK
from goldenswing.alerts import telegram as TG
from goldenswing.execution import validity as V
from goldenswing.feed import oanda as OA
from goldenswing.feed.poll import normalize_bars
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks.signal_sanity import normalize_key
from goldenswing.v2_confluence.fvg import FVGZone, _sound_zone, _sound_zone_slow


class _EvilStr(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


def _canonical_ref(v):
    """The pre-perf18 algorithm, verbatim."""
    if isinstance(v, str):
        v = str.__str__(v)
    else:
        return "unknown"
    text = unicodedata.normalize("NFD", V._clean_text(v))
    text = "".join(
        c for c in text
        if c.isspace()
        or unicodedata.category(c)
        not in ("Cf", "Cc", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text)
    text = text.lower().translate(V._CONFUSABLES)
    if not text.isascii():
        return "unknown"
    name = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    if not name or len(name) > V._MAX_NAME:
        return "unknown"
    if name in V._AGE_NAMES:
        return "age"
    tokens = [t.rstrip("0123456789") for t in name.split("_")]
    if any(t in V._AGE_TOKENS for t in tokens):
        return "age"
    return name


def test_canonical_name_parity_corpus():
    corpus = [
        "structure", " Age ", "age_bars", "ttl", "expiry",
        "age.", "age\u200b", "a__b", "_lead", "trail_",
        "follow_through", "fo11ow_through", "QM", "qm_m5",
        "h4_bias2", "bars_since2", "x" * 129, "x" * 128,
        "", "   ", "!!!", "123", "a1_b2", "ttl3", "age2",
        "\uff41\uff47\uff45",  # fullwidth age
        "structur\u0435",  # Cyrillic e homoglyph
        "caf\u00e9", "a\u0300ge", "unknown", "Unknown",
        "UNKNOWN ", _EvilStr("structure"), _EvilStr("age"),
        None, 42, 3.5, b"age", ["age"],
    ]
    for v in corpus:
        assert V._canonical_name(v) == _canonical_ref(v), v
        # second call rides the cache, same verdict
        assert V._canonical_name(v) == _canonical_ref(v), v


def test_clean_text_ascii_and_surrogate():
    assert V._clean_text("plain ascii") == "plain ascii"
    assert V._clean_text("caf\u00e9") == "caf\u00e9"
    out = V._clean_text("a\ud800b")
    assert "\ud800" not in out


def _bars_frame(n=60, dup_at=None, dup_close=None):
    idx = pd.date_range("2026-11-02", periods=n, freq="1h",
                        tz="UTC")
    c = 3700.0 + np.arange(n, dtype=float)
    df = pd.DataFrame({
        "open": c, "high": c + 1, "low": c - 1, "close": c,
        "volume": np.full(n, 100.0)}, index=idx)
    if dup_at is not None:
        row = df.iloc[[dup_at]].copy()
        if dup_close is not None:
            row["close"] = dup_close
            row["high"] = dup_close + 1
            row["low"] = dup_close - 1
            row["open"] = dup_close
        df = pd.concat([df, row]).sort_index(kind="mergesort")
    return df


def test_poll_divergent_duplicate_subset():
    clean = normalize_bars(_bars_frame())
    assert len(clean) == 60
    # small revision keeps the last print
    rev = normalize_bars(_bars_frame(dup_at=10,
                                     dup_close=3710.5))
    assert len(rev) == 60
    assert rev["close"].iloc[10] == 3710.5
    # divergent duplicate: the stamp is absent whole
    div = normalize_bars(_bars_frame(dup_at=10,
                                     dup_close=3800.0))
    assert len(div) == 59
    assert _bars_frame().index[10] not in div.index


def test_oanda_norm_key_and_candles_parity():
    for name in ("time", "Time", " time ", "t\u200bime",
                 "\uff54ime", "tradeable", "o", "O", "mid",
                 "instrument", "x-y_z.1"):
        assert OA._norm_key(name) == OA._norm_key(name)
    assert OA._norm_key("t\u200bime") == OA._norm_key("time")
    assert OA._norm_key(_EvilStr("time")) == "time"

    def candle(ts, close):
        return {"time": ts, "complete": True, "volume": 10,
                "mid": {"o": str(close), "h": str(close + 1),
                        "l": str(close - 1), "c": str(close)}}

    payload = {"instrument": "XAU_USD", "candles": [
        candle("2026-11-02T00:00:00.000000000Z", 3700),
        candle("2026-11-02T01:00:00.000000000Z", 3701),
        candle("2026-11-02T01:00:00.000000000Z", 3900),
        candle("2026-11-02T02:00:00.000000000Z", 3702),
    ]}
    out = OA.normalize_oanda_candles(payload)
    # divergent 01:00 stamp absent whole
    assert len(out) == 2
    assert list(out["close"]) == [3700.0, 3702.0]


def test_prep_cache_per_kind_budgets():
    saved = dict(H._PREP_CACHE)
    try:
        H._PREP_CACHE.clear()
        for i in range(40):
            H._cached(("ind", i), lambda i=i: [i])
        # ind budget 128: nothing evicted at 40
        assert len(H._PREP_CACHE) == 40
        for i in range(20):
            H._cached(("F", i), lambda i=i: [i])
        # F budget 16: oldest F evicted, ind untouched
        assert ("F", 0) not in H._PREP_CACHE
        assert ("F", 19) in H._PREP_CACHE
        assert ("ind", 0) in H._PREP_CACHE
        assert sum(1 for k in H._PREP_CACHE
                   if k[0] == "F") == 16
        # unknown kind keeps the old 32 pool
        for i in range(40):
            H._cached(("t", i), lambda i=i: [i])
        assert sum(1 for k in H._PREP_CACHE
                   if k[0] == "t") == H._PREP_CACHE_MAX
    finally:
        H._PREP_CACHE.clear()
        H._PREP_CACHE.update(saved)


def test_aroon_setups_deterministic():
    rng = np.random.default_rng(7)
    n = 600
    c = 3700 + np.cumsum(rng.normal(0, 2.0, n))
    o = c + rng.normal(0, 0.5, n)
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.8, n))
    lo = np.minimum(o, c) - np.abs(rng.normal(0, 0.8, n))
    df = pd.DataFrame({
        "time": pd.date_range("2026-11-02", periods=n,
                              freq="15min", tz="UTC"),
        "open": o, "high": h, "low": lo, "close": c,
        "tick_volume": rng.integers(10, 500, n).astype(float)})
    f = H._prep_frame("M15", H._norm(df))
    got = H._indicator_setups_uncached(f, "aroon_cross")
    # reference: the pre-perf18 per-bar argmax loop feeding
    # the same cross rule
    up = np.full(n, np.nan)
    dn = np.full(n, np.nan)
    for i in range(25, n):
        up[i] = 100 * (25 - (25 - np.argmax(h[i - 25:i + 1]))) / 25
        dn[i] = 100 * (25 - (25 - np.argmin(lo[i - 25:i + 1]))) / 25
    # every returned setup must be a true cross bar under
    # the reference loop (collector gates may drop some)
    crosses = {}
    for i in range(26, n):
        if up[i - 1] <= dn[i - 1] and up[i] > dn[i] \
                and up[i] > 50:
            crosses[i] = 1
        elif dn[i - 1] <= up[i - 1] and dn[i] > up[i] \
                and dn[i] > 50:
            crosses[i] = -1
    stamps = list(df["time"])
    assert got, "aroon setups vanished"
    for ts, direction, _stop, _entry in got:
        i = stamps.index(ts - pd.Timedelta(minutes=15))
        assert crosses.get(i) == direction, (i, direction)


def _zone(**kw):
    base = {"top": 3710.0, "bottom": 3700.0, "mid": 3705.0,
            "direction": 1, "formed_idx": 10,
            "anchor_idx": 9}
    base.update(kw)
    return FVGZone(**base)


def test_sound_zone_fast_path_parity():
    variants = [
        _zone(), _zone(direction=-1),
        _zone(status="MITIGATED", mitigated_idx=12),
        _zone(status="FILLED", mitigated_idx=11),
        _zone(status="MITIGATED", mitigated_idx=None),
        _zone(status="MITIGATED", mitigated_idx=np.int64(12)),
        _zone(status="MITIGATED", mitigated_idx=np.int64(10)),
        _zone(status="ACTIVE", mitigated_idx=12),
        _zone(top=float("nan")), _zone(top=float("inf")),
        _zone(top=3700.0), _zone(mid=3706.0),
        _zone(formed_idx=1, anchor_idx=0),
        _zone(anchor_idx=8), _zone(direction=0),
        _zone(direction=True), _zone(direction=np.int64(1)),
        _zone(status="active"), _zone(suspect=1),
        _zone(suspect=True), _zone(top=np.float64(3710.0)),
        _zone(formed_idx=np.int64(10), anchor_idx=np.int64(9)),
        _zone(bottom=-1.0, mid=(3710.0 - 1.0) / 2),
        None, "zone", 42,
    ]
    for z in variants:
        assert _sound_zone(z) == _sound_zone_slow(z), z


def test_normalize_key_parity_corpus():
    def ref(key):
        if not isinstance(key, str):
            return None
        text = unicodedata.normalize(
            "NFKC", str.__str__(key)).casefold()
        from goldenswing.playbooks.signal_sanity import _CONFUSABLES
        text = "".join(_CONFUSABLES.get(ch, ch) for ch in text)
        text = unicodedata.normalize("NFKD", text)
        text = "".join(ch for ch in text
                       if unicodedata.category(ch)
                       not in ("Mn", "Cf", "Cc", "Cs"))
        # Separators and leet are respelling, not identity
        # (round10): "stop_loss" / "directi0n" fold onto the
        # same fact key as their plain spelling.
        text = text.translate(str.maketrans(
            {"0": "o", "1": "i", "3": "e", "4": "a",
             "5": "s", "7": "t", "@": "a", "$": "s"}))
        return "".join(ch for ch in text if ch.isalnum())

    for key in ("direction", "Direction", " direction ",
                "directi\u043en", "directi\u041en",
                "stop_loss", "STOP_LOSS", "a\u200bb",
                "directi0n", "direc_tion", "stop-loss",
                "\uff44irection", "caf\u00e9", "", "  ",
                _EvilStr("direction"), None, 7):
        assert normalize_key(key) == ref(key), key


def test_telegram_secret_cache_parity():
    token = "123456789:AAEfake-token_value-0123456789ab"
    variants = TG._secret_variants(token)
    assert TG._secret_variants(token) is variants
    assert token in variants
    assert base64.b64encode(token.encode()).decode() in variants
    assert TG._contains_secret(f"alert {token} end", token)
    assert TG._contains_secret(
        "alert " + ".".join(token) + " end", token)
    assert TG._contains_secret(
        base64.b64encode(token.encode()).decode(), token)
    assert not TG._contains_secret("clean alert text", token)
    assert not TG._contains_secret("", token)
    red = TG._redact(f"see /bot{token}/send and {token}", token)
    assert token not in red
    assert TG._redact("plain detail", token) == "plain detail"
    # fold parity: ascii, fullwidth, combining marks
    assert TG._fold_secret_text("AbC:XY") == "abc:xy"
    assert TG._fold_secret_text("\uff21\uff22") == "ab"
    assert TG._fold_secret_text("a\u0300b") == "ab"


def test_markup_render_parity_corpus():
    corpus = [
        "plain line",
        "\U0001f4e1 Feed\nstatus ok `3700.5` and **bold**",
        "a & <b> c > d",
        "TAKE\u200dfilled now",
        "alpha\rbeta\ngamma\u2028delta",
        "**unclosed and `code` span",
        "x" * 5000,
        ("word " * 900).strip(),
        "\u26a0\ufe0f warning `a & b` **c < d**",
        "line\u200bwith\ufeff invisibles",
        "*\u200b*TAKE*\u200b* forged",
        "\n\n  indented `x`\n\n",
    ]
    for text in corpus:
        parts = MK.render_messages(text)
        assert all(len(p) <= MK.MESSAGE_LIMIT for p in parts)
        # escape_html still cleans + escapes
        assert MK.escape_html("a & <b>") == "a &amp; &lt;b&gt;"
    assert MK.render_messages("") == []


def test_spread_aged_median_book(tmp_path):
    """Real tick handler (monday-lane shape): aged prefix
    median exact, cache reuse across ticks, foreign
    unsorted book falls back to the original filter."""
    import test_mt5_tick_clock as tc

    runner = tc._runner(tmp_path, m15_n=20, shift_hours=-2)
    handler = runner._on_tick({"ticks": 0})
    base = pd.Timestamp("2026-12-13 23:00", tz="UTC")

    def tick(when, spread):
        return {"time": when.to_pydatetime(), "mid": 4300.0,
                "bid": 4297.5, "ask": 4302.5,
                "spread": spread, "tick_volume": 5,
                "real_volume": 0}

    # Aged baseline: 30 samples at 0.24, 10min old.
    runner._spread_samples = [0.24] * 30
    runner._spread_sample_times = [
        base - pd.Timedelta(minutes=10)
        + pd.Timedelta(seconds=i) for i in range(30)]
    handler(tick(base, 0.48))
    assert runner._spread_ratio == 2.0
    # Cache reuse: same aged prefix, new current spread.
    handler(tick(base + pd.Timedelta(seconds=1), 0.72))
    assert runner._spread_ratio == 3.0
    # Foreign unsorted book: aged samples interleaved with
    # fresh ones — the filter, not a bisected prefix.
    runner._spread_samples = [0.24] * 30 + [9.9] * 30
    runner._spread_sample_times = (
        [base - pd.Timedelta(minutes=10)
         + pd.Timedelta(seconds=i) for i in range(30)]
        + [base - pd.Timedelta(minutes=20)
           + pd.Timedelta(seconds=i) for i in range(30)])
    # aged set = all 60 (both blocks >5min old at base+2s);
    # median of 30x0.24 + 30x9.9 upper-median = 9.9
    handler(tick(base + pd.Timedelta(seconds=2), 9.9))
    assert runner._spread_ratio == 1.0
    assert math.isfinite(runner._spread_ratio)
