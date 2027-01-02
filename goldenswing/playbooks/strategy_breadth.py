"""Strategy-breadth organs (2026-12-12, owner: no divine approach).

Untouched families built as organs, judged on marginal contribution
inside composition — never solo pass/fail.  Unregistered.

PRE-DECLARED (fixed before measuring; variants labelled):
Unified exits everywhere: entry at decision-bar close, structural or
1.0xATR stop, 1.5R target, timeout 96 M15 bars (48 H1), stop-first,
spread $0.24 charged against R.  Non-overlap per variant.  Halves
split by entry time.  Validity by conviction: sequences die on
evidence (close beyond stop, move already paid 1R), never bar count.

1 ICHIMOKU (H1, classic 9/26/52, displacement 26): bias organ =
  price vs cloud + Tenkan/Kijun relation + Chikou vs price 26 bars
  back, scored -3..+3; cloud twist ahead recorded.  Triggers on M15:
  kijun_bounce (pullback touches asof H1 Kijun in bias direction,
  then confirmation candle completes the sequence), cloud_break
  (M15 close crosses asof cloud edge with bias), tk_cross (H1 TK
  cross in cloud direction, entry next M15 close).  Ablations:
  no_ichimoku_bias (same triggers ungated), sma_bias_gate (owner
  HTF SMA bias instead — does Ichimoku bias beat the incumbent?).
2 CANDLESTICK LIBRARY (M15): engulfing, pin, star (morning/evening),
  doji_reject (dragonfly/gravestone), three_soldiers/crows, harami
  break, tweezer, inside_break.  Marginal test: as the confirmation
  stage after existing triggers (market_maker.gen_triggers) —
  entry when the pattern completes while the setup is still valid;
  per-family expectancy vs trigger-only on the same subset and vs
  any-confirmation.  A pattern that only "works" alone earns nothing.
3 CHART PATTERNS (H1 swings w=3): double top/bottom, head &
  shoulders / inverse, triangles (asc/desc/sym), flags, wedges,
  channel break.  Entry at neckline/boundary breakout close.
  Composed gate: HTF SMA bias agreement vs ungated ablation;
  measured-move target = labelled variant.
4 INTERNAL/EXTERNAL STRUCTURE: external leg = H4 swing-to-swing;
  internal = M15 BOS direction inside the current external leg.
  Census read: state at entry of composed trigger trades
  (aligned / counter / internal CHoCH against external) and
  fractal BOS alignment count across M5/M15/H1/H4 — does the read
  separate expectancy, and does gating on it earn?
"""
from __future__ import annotations

import math
from types import MappingProxyType

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.base import sound_ohlc_frame
from goldenswing.playbooks.common import _float_array
from goldenswing.playbooks.market_maker import asof_series, stats
from goldenswing.playbooks.owner_method import bos_events, direction_series, swings
from goldenswing.playbooks.signal_sanity import clean_text

SPREAD = 0.24

_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _exact_dir(value) -> int:
    # Exact types only (census7a): lying int/float subclasses
    # and Decimal/Fraction dress mint sides/prices never
    # declared, exactly as base._exact_direction refuses.
    if type(value) not in _EXACT_NUMBERS:
        return 0
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return 0
    return int(out) if out in (1.0, -1.0) else 0


def _finite_pos(value) -> float | None:
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return None
    return out if math.isfinite(out) and 0 < out <= 10 ** 7 else None


_TF_MIN = MappingProxyType(
    {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440})


def _frame_ok(df, tf: str) -> bool:
    """Sound OHLC + time column + median spacing is ``tf``."""
    if type(tf) is not str or tf not in _TF_MIN \
            or not sound_ohlc_frame(df) or len(df) < 3 \
            or "time" not in df \
            or list(df.columns).count("time") != 1:
        return False
    # A string/epoch time column is not a clock (round8):
    # it parsed here, then crashed every Timedelta read
    # downstream, or silently named a different era.
    if not pd.api.types.is_datetime64_any_dtype(df["time"]):
        return False
    try:
        times = pd.DatetimeIndex(df["time"])
    except (TypeError, ValueError, OverflowError):
        return False
    if isinstance(df.index, pd.DatetimeIndex) and (
            (df.index.tz is None) != (times.tz is None)
            or not (df.index.asi8 == times.asi8).all()):
        return False
    if times.hasnans or not times.is_monotonic_increasing \
            or times.has_duplicates:
        return False
    diffs = np.diff(times.asi8) / 60e9
    want = float(_TF_MIN[tf])
    if not (0.98 * want <= np.median(diffs) <= 1.02 * want
            and diffs.min() >= 0.5 * want):
        return False
    # Clock phase (round13): spacing-correct M15 at :07 is
    # not the M15 clock.  Sub-hourly/hourly phase binds in
    # the frame's own tz; H4/D1 phase is server-tz dependent.
    if _TF_MIN[tf] <= 60:
        return bool((times.minute % _TF_MIN[tf] == 0).all()
                    and (times.second == 0).all()
                    and (times.microsecond == 0).all())
    return True


def _asof_age_ok(htf, tf: str, times) -> np.ndarray:
    """Per query bar: last closed HTF bar is fresh (TF + long
    weekend), not an ancient dead-feed bar voting forever."""
    if type(tf) is not str or tf not in _TF_MIN \
            or not _frame_ok(htf, tf):
        return np.zeros(len(times), dtype=bool) \
            if hasattr(times, "__len__") \
            else np.zeros(0, dtype=bool)
    h_times = pd.DatetimeIndex(htf["time"])
    q_times = pd.DatetimeIndex(times) \
        if pd.api.types.is_datetime64_any_dtype(
            getattr(times, "dtype", None)) \
        or isinstance(times, pd.DatetimeIndex) else None
    if q_times is None or (h_times.tz is None) \
            != (q_times.tz is None):
        return np.zeros(len(times), dtype=bool)
    end = (h_times + pd.Timedelta(minutes=_TF_MIN[tf])).to_numpy()
    q = (q_times + pd.Timedelta(minutes=15)).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    age = (pd.DatetimeIndex(q).asi8
           - pd.DatetimeIndex(end).asi8[np.maximum(idx, 0)]) / 60e9
    return (idx >= 0) & (age <= _TF_MIN[tf] + 96 * 60)


# Plain-English secret vocabulary (round12): login code /
# one-time code / card + account number / authvalue and
# kin, plurals/compounds/reversed, plus encoded dress.
# The shared secret gate (signal_sanity, another slice)
# does not know these synonyms yet, so text this module
# journals is checked locally until the root learns them.
# Honest facts (sweep_index, session_*, pin_bar, pinned,
# keyboard, author) normalize to none of these compounds.
_SECRET_SYNONYMS = frozenset({
    "logincode", "onetimecode", "recoverycode",
    "securitycode", "verificationpin", "cardnumber",
    "accountnumber", "routingnumber", "socialsecurity",
    "socialsecuritynumber", "dateofbirth", "passportnumber",
    "driverslicense", "keyvalue", "authvalue", "authdata",
    "keydata", "pwdvalue", "otpvalue", "jwtvalue",
    "hmacvalue", "hmacdata", "pinvalue", "seedvalue",
    "seeddata", "securityanswer", "recoverywords",
    "backupphrase", "keychain", "keyring", "truststore",
    "dotenv", "keyfile", "keypair", "csrf", "xsrf",
    "cvv", "cvc", "iban", "ssn", "cred", "creds",
    "nekot", "terces", "drowssap", "sklive",
})


def _secret_synonym_text(value, _depth=0) -> bool:
    if type(value) is not str or _depth > 3:
        return False
    norm = "".join(ch for ch in value.lower() if ch.isalnum())
    if any(word in norm for word in _SECRET_SYNONYMS):
        return True
    if norm == "login" or value.strip().lower().startswith(
            ("login:", "login =")):
        return True
    if _depth == 3 or len(value) > 4096:
        return False
    import base64
    import codecs
    blobs = [value[::-1], codecs.encode(value, "rot13")]
    compact = "".join(value.split())
    for decoder in (base64.b64decode, base64.b32decode):
        try:
            blobs.append(decoder(
                compact + "=" * (-len(compact) % 8)).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not encoding
            pass
    return any(_secret_synonym_text(b, _depth + 1)
               for b in blobs if b != value)


def load(tf: str, root="~/workspace/gs-mt5-export-20261211"):
    """Load one MT5 export CSV from ``root``.

    Round11: a URL root fetched remote content, ``~other``
    expanded into another home, and a symlinked CSV escaped
    the root entirely.  The file must resolve inside the
    resolved root, and its content must be a sound frame on
    the labelled clock before any consumer sees it.
    """
    if type(tf) is not str or tf not in _TF_MIN \
            or type(root) is not str or not root \
            or len(root) > 512 \
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in root) \
            or "://" in root \
            or ".." in root.replace("\\", "/").split("/"):
        raise ValueError("unknown timeframe or root")
    import os
    from pathlib import Path
    expanded = os.path.expanduser(root)
    if expanded == root and root.startswith("~"):
        raise ValueError("unknown timeframe or root")
    root_path = Path(expanded).resolve()
    p = root_path / f"mt5-{tf}-20251201-20261211.csv"
    resolved = p.resolve()
    if resolved.parent != root_path or not resolved.is_file():
        raise ValueError("export file escapes root")
    # Fd-pin (round12): swapping the CSV name for an outside
    # symlink between resolve and read must neither publish
    # the attacker inode nor read it.  Open the resolved
    # file itself with O_NOFOLLOW and read that descriptor.
    import stat as _stat
    try:
        fd = os.open(resolved,
                     os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise ValueError("export file escapes root") from None
    try:
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("export file escapes root")
        with os.fdopen(fd, "rb") as fh:
            fd = None
            df = pd.read_csv(fh, parse_dates=["time"])
    finally:
        if fd is not None:
            os.close(fd)
    if not _frame_ok(df, tf):
        raise ValueError("export frame is not sound OHLC")
    return df


def simulate(df, i, d, stop, rr=1.5, timeout=96, spread=SPREAD):
    """Entry close[i]; exits from i+1, stop-first. Returns R or
    None.  Junk geometry (NaN/wrong-side stop, direction
    0/2/True, negative index wrapping, negative rr/spread)
    returns None, never a fabricated R (play5b audit)."""
    d = _exact_dir(d)
    stop = _finite_pos(stop)
    if d == 0 or stop is None or not sound_ohlc_frame(df) \
            or type(i) not in _EXACT_INTS \
            or type(timeout) is not int \
            or not 1 <= timeout <= 1_000_000 \
            or _finite_pos(rr) is None or float(rr) > 100 \
            or type(spread) not in _EXACT_NUMBERS \
            or not math.isfinite(float(spread)) \
            or not 0 <= float(spread) <= 100 \
            or i < 0 or i + 1 >= len(df):
        return None
    i = int(i)
    c = df["close"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); o = df["open"].to_numpy(float)
    entry = c[i]; risk = (entry - stop) * d
    if not entry * 1e-9 < risk <= entry:
        return None
    target = entry + d * rr * risk
    cost = spread / risk
    for j in range(i + 1, min(len(df), i + 1 + timeout)):
        if not all(0.5 * entry <= v <= 2.0 * entry
                   for v in (o[j], h[j], lo[j], c[j])):
            # Whole-bar scale (round13): foreign low/high
            # beside a gold open minted stop/target fills.
            return None
        if d > 0:
            if lo[j] <= stop:
                return (min(float(o[j]), stop) - entry) / risk - cost
            if h[j] >= target:
                return rr - cost
        else:
            if h[j] >= stop:
                return (entry - max(float(o[j]), stop)) / risk - cost
            if lo[j] <= target:
                return rr - cost
    if i + timeout >= len(df):
        # Truncated horizon is unmeasured, never a booked
        # timeout R at data end (round11).
        return None
    j = i + timeout
    return d * (c[j] - entry) / risk - cost


def run_trades(df, trades, timeout=96):
    """trades: list of (bar, dir, stop, tag). Non-overlap, stats+halves."""
    if not sound_ohlc_frame(df):
        out = stats([])
        out.update({"h1": None, "h2": None, "n1": 0, "n2": 0})
        return out
    # Exact roster only (round13): a generator is exhausted
    # by its first reader and a dict/str roster is not a
    # trade list — both read absent, never one-shot trades.
    trades = list(trades) if type(trades) in (list, tuple) \
        else []
    clean, seen_t = [], set()
    for tr in trades[:100_000]:
        if type(tr) not in (list, tuple) or len(tr) != 4:
            continue
        i, d, stop, tag = tr
        if type(i) not in _EXACT_INTS \
                or not clean_text(tag) \
                or _secret_synonym_text(tag) \
                or _exact_dir(d) == 0 \
                or _finite_pos(stop) is None:
            continue
        i = int(i)
        # Jitter within a tick is the same setup respelled
        # (census8c), not a second independent trade.
        if any(si == i and sd == _exact_dir(d)
               and abs(ss - float(stop)) <= 0.05
               for si, sd, ss in seen_t):
            continue
        seen_t.add((i, _exact_dir(d), float(stop)))
        clean.append((i, _exact_dir(d), float(stop), tag))
    trades = sorted(clean)
    rs, times, busy_until = [], [], -1
    half = len(df) // 2
    h1, h2 = [], []
    for i, d, stop, _tag in trades:
        if i <= busy_until:
            continue
        r = simulate(df, i, d, stop, timeout=timeout)
        if r is None or not math.isfinite(r):
            continue
        rs.append(r); times.append(i)
        (h1 if i < half else h2).append(r)
        busy_until = i + 1  # next signal may follow; overlap of exits ok
    out = stats(rs)
    out["h1"] = stats(h1).get("exp"); out["h2"] = stats(h2).get("exp")
    out["n1"] = len(h1); out["n2"] = len(h2)
    return out


# ---------------------------------------------------------------- ichimoku
def ichimoku(df, tenkan=9, kijun=26, senkou_b=52, disp=26):
    for _p in (tenkan, kijun, senkou_b):
        if type(_p) is not int or not 1 <= _p <= 10_000:
            raise ValueError("ichimoku periods must be positive ints")
    if not tenkan <= kijun <= senkou_b:
        raise ValueError("ichimoku periods out of order")
    if type(disp) is not int or not 1 <= disp <= 10_000 \
            or not sound_ohlc_frame(df) or disp >= len(df):
        raise ValueError(
            "ichimoku displacement must be in [1, len(df))")
    # (sound_ohlc_frame already enforced above; a second full
    # scan here was unreachable and doubled validation cost on
    # every backtest call.)
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float); n = len(df)

    def mid(period):
        # Rolling (deque, O(n)) window extremes: the per-bar
        # slice loop cost ~7s per 100k bars and stalled the
        # batch13 full backtest inside _amax.  sound_ohlc_frame
        # above guarantees finite bars, so rolling max/min
        # select exactly the values the slices did, and
        # min_periods=period keeps the first period-1 bars NaN
        # (all-NaN when period > n), bit-identical output.
        hi = pd.Series(h).rolling(
            period, min_periods=period).max().to_numpy()
        lw = pd.Series(lo).rolling(
            period, min_periods=period).min().to_numpy()
        return (hi + lw) / 2

    tk, kj = mid(tenkan), mid(kijun)
    span_a_raw = (tk + kj) / 2
    span_b_raw = mid(senkou_b)
    # cloud at bar i = spans computed disp bars ago
    span_a = np.full(n, np.nan); span_b = np.full(n, np.nan)
    span_a[disp:] = span_a_raw[:-disp]; span_b[disp:] = span_b_raw[:-disp]
    cloud_top = np.fmax(span_a, span_b); cloud_bot = np.fmin(span_a, span_b)
    # future cloud (twist ahead): raw spans at i vs i-1 sign flip
    twist = np.zeros(n, dtype=int)
    diff = span_a_raw - span_b_raw
    twist[1:] = ((diff[1:] > 0) & (diff[:-1] <= 0)).astype(int) \
        - ((diff[1:] < 0) & (diff[:-1] >= 0)).astype(int)
    # bias score -3..+3
    score = np.zeros(n, dtype=int)
    score += np.where(c > cloud_top, 1, np.where(c < cloud_bot, -1, 0))
    score += np.where(tk > kj, 1, np.where(tk < kj, -1, 0))
    chikou = np.full(n, np.nan); chikou[disp:] = c[:-disp]
    score += np.where(c > chikou, 1, np.where(c < chikou, -1, 0))
    score[np.isnan(cloud_top)] = 0
    return {'tenkan': tk, 'kijun': kj, 'span_a': span_a,
                'span_b': span_b, 'cloud_top': cloud_top,
                'cloud_bot': cloud_bot, 'twist': twist, 'score': score}


def ichimoku_trades(m15, h1, h4):
    """Returns dict variant -> trades on m15."""
    _empty = {k: [] for k in (
        "kijun_bounce", "kijun_bounce_nobias",
        "kijun_bounce_smagate", "cloud_break",
        "cloud_break_nobias", "tk_cross", "tk_cross_nobias")}
    if not _frame_ok(m15, "M15") or not _frame_ok(h1, "H1") \
            or (pd.DatetimeIndex(m15["time"]).tz is None) \
            != (pd.DatetimeIndex(h1["time"]).tz is None):
        return _empty
    # A corrupt H4 frame kills only the SMA-gate variant,
    # never the measured cloud/kijun shapes themselves.
    h4_ok = _frame_ok(h4, "H4") and (
        pd.DatetimeIndex(h4["time"]).tz is None) == (
        pd.DatetimeIndex(m15["time"]).tz is None)
    ich = ichimoku(h1)
    atr15 = atr_series(m15["high"].to_numpy(float),
                       m15["low"].to_numpy(float),
                       m15["close"].to_numpy(float))
    c = m15["close"].to_numpy(float); lo = m15["low"].to_numpy(float)
    h = m15["high"].to_numpy(float)
    score = asof_series(h1, ich["score"].astype(float), "H1", m15["time"])
    kijun = asof_series(h1, ich["kijun"], "H1", m15["time"])
    ctop = asof_series(h1, ich["cloud_top"], "H1", m15["time"])
    cbot = asof_series(h1, ich["cloud_bot"], "H1", m15["time"])
    sma_bias = _htf_sma_bias(m15, h1, h4) if h4_ok \
        else np.zeros(len(m15), dtype=int)
    # Stale H1 reads (dead feed) vote for nothing.
    _fresh = _asof_age_ok(h1, "H1", m15["time"])
    # Own copies before writing NaN: an asof view over a
    # read-only/CoW caller array must never be written.
    score, kijun, ctop, cbot = (
        np.array(a, dtype=float, copy=True)
        for a in (score, kijun, ctop, cbot))
    for _arr in (score, kijun, ctop, cbot):
        _arr[~_fresh] = np.nan
    out = {k: [] for k in (
        "kijun_bounce", "kijun_bounce_nobias", "kijun_bounce_smagate",
        "cloud_break", "cloud_break_nobias", "tk_cross",
        "tk_cross_nobias")}
    n = len(m15)
    for i in range(60, n - 1):
        if np.isnan(score[i]) or np.isnan(kijun[i]):
            continue
        for d in (1, -1):
            bias_ok = score[i] * d >= 2
            sma_ok = sma_bias[i] == d
            # kijun bounce: touch kijun this bar, close back in dir,
            # confirmation candle same/next bars handled by close shape
            touched = (lo[i] <= kijun[i] <= h[i])
            reclaim = (c[i] > kijun[i]) if d > 0 else (c[i] < kijun[i])
            approach = (c[i - 1] > kijun[i]) if d > 0 else (c[i - 1] < kijun[i])
            if touched and reclaim and approach \
                    and np.isfinite(atr15[i]) and atr15[i] > 0:
                pat = candle_pattern(m15, i, d)
                if pat:
                    stop = kijun[i] - d * 0.5 * atr15[i]
                    if _finite_pos(stop) is None \
                            or (c[i] - stop) * d <= 0:
                        continue
                    t = (i, d, stop, pat)
                    out["kijun_bounce_nobias"].append(t)
                    if bias_ok:
                        out["kijun_bounce"].append(t)
                    if sma_ok:
                        out["kijun_bounce_smagate"].append(t)
            # cloud break: close crosses cloud edge in d
            edge = ctop[i] if d > 0 else cbot[i]
            prev_edge = ctop[i - 1] if d > 0 else cbot[i - 1]
            crossed = (c[i - 1] <= prev_edge < c[i]) if d > 0 else \
                (c[i - 1] >= prev_edge > c[i])
            if crossed and np.isfinite(edge) \
                    and np.isfinite(atr15[i]) and atr15[i] > 0:
                stop = c[i] - d * 1.0 * atr15[i]
                if _finite_pos(stop) is None:
                    continue
                t = (i, d, stop, "cloud_break")
                out["cloud_break_nobias"].append(t)
                if score[i] * d >= 1:
                    out["cloud_break"].append(t)
    # TK cross on H1, entry first M15 bar after H1 close
    tk, kj = ich["tenkan"], ich["kijun"]
    h1_end = (h1["time"] + pd.Timedelta(minutes=60)).to_numpy()
    m15_end = (m15["time"] + pd.Timedelta(minutes=15)).to_numpy()
    for j in range(60, len(h1)):
        if np.isnan(tk[j]) or np.isnan(kj[j]):
            continue
        for d in (1, -1):
            cross = (tk[j - 1] <= kj[j - 1] and tk[j] > kj[j]) if d > 0 \
                else (tk[j - 1] >= kj[j - 1] and tk[j] < kj[j])
            if not cross:
                continue
            # Entry at the NEXT M15 close after the H1 cross
            # bar ends, not the simultaneous close (play6b).
            i = int(np.searchsorted(m15_end, h1_end[j],
                                    side="right"))
            # Entry bar must exist and the cross must be fresh
            # against it: an ancient H1 cross used to map onto
            # M15 bar 0 / the first bar after a long gap.
            if i >= n - 1 or not np.isfinite(atr15[i]) \
                    or atr15[i] <= 0 \
                    or (pd.Timestamp(m15_end[i])
                        - pd.Timestamp(h1_end[j])
                        ).total_seconds() / 60 > 60 + 96 * 60:
                continue
            stop = c[i] - d * 1.0 * atr15[i]
            if _finite_pos(stop) is None:
                continue
            out["tk_cross_nobias"].append((i, d, stop, "tk"))
            if ich["score"][j] * d >= 2:
                out["tk_cross"].append((i, d, stop, "tk"))
    return out


def _htf_sma_bias(m15, h1, h4):
    if not _frame_ok(m15, "M15") or not _frame_ok(h1, "H1") \
            or not _frame_ok(h4, "H4") or len({
                pd.DatetimeIndex(f["time"]).tz is None
                for f in (m15, h1, h4)}) > 1:
        return np.zeros(len(m15), dtype=int) \
            if type(m15) is pd.DataFrame \
            else np.zeros(0, dtype=int)
    d1 = asof_series(h1, direction_series(h1).astype(float), "H1",
                     m15["time"])
    d4 = asof_series(h4, direction_series(h4).astype(float), "H4",
                     m15["time"])
    bias = np.zeros(len(m15), dtype=int)
    bias[(d1 == 1) & (d4 == 1)] = 1
    bias[(d1 == -1) & (d4 == -1)] = -1
    bias[~_asof_age_ok(h1, "H1", m15["time"])] = 0
    bias[~_asof_age_ok(h4, "H4", m15["time"])] = 0
    return bias


# ------------------------------------------------------------- candlesticks
def candle_pattern(df, k, d):
    """Pattern completing at bar k in direction d, or None.
    Families: engulfing, pin, star, doji_reject, three, harami,
    tweezer, inside_break."""
    if not sound_ohlc_frame(df):
        return None
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    return _pattern_arrays(o, h, lo, c, k, d)


def _pattern_arrays(o, h, lo, c, k, d):
    o, h, lo, c = (_float_array(o), _float_array(h),
                   _float_array(lo), _float_array(c))
    if o is None or h is None or lo is None or c is None \
            or not len(o) == len(h) == len(lo) == len(c) \
            or _exact_dir(d) == 0 or type(k) is not int \
            or k < 3 or k >= len(c) \
            or not np.isfinite(
                [o[k], h[k], lo[k], c[k], o[k - 1], h[k - 1],
                 lo[k - 1], c[k - 1], o[k - 2], h[k - 2],
                 lo[k - 2], c[k - 2]]).all() \
            or h[k] < lo[k] or h[k - 1] < lo[k - 1] \
            or h[k - 2] < lo[k - 2] \
            or min(o[k], h[k], lo[k], c[k]) <= 0:
        return None
    body = abs(c[k] - o[k]); rng = max(h[k] - lo[k], 1e-12)
    up_wick = h[k] - max(o[k], c[k]); dn_wick = min(o[k], c[k]) - lo[k]
    bull = c[k] > o[k]; bear = c[k] < o[k]
    if d > 0:
        if bull and c[k - 1] < o[k - 1] and c[k] >= o[k - 1] \
                and o[k] <= c[k - 1]:
            return "engulfing"
        if dn_wick >= 2 * max(body, 1e-12) and (c[k] - lo[k]) / rng >= 0.6:
            return "pin"
        # morning star: down bar, small body, up bar into first body
        if c[k - 2] < o[k - 2] and abs(c[k - 1] - o[k - 1]) <= \
                0.3 * abs(c[k - 2] - o[k - 2]) and bull and \
                c[k] > (o[k - 2] + c[k - 2]) / 2:
            return "star"
        if body <= 0.1 * rng and dn_wick >= 0.6 * rng:
            return "doji_reject"
        if all(c[k - j] > o[k - j] for j in range(3)) and \
                c[k] > c[k - 1] > c[k - 2]:
            return "three"
        if h[k - 1] <= h[k - 2] and lo[k - 1] >= lo[k - 2] and \
                c[k] > h[k - 1]:
            return "inside_break"
        if abs(c[k - 1] - o[k - 1]) <= 0.5 * abs(c[k - 2] - o[k - 2]) \
                and c[k - 2] < o[k - 2] and bull and c[k] > h[k - 1]:
            return "harami"
        if abs(lo[k] - lo[k - 1]) <= 0.1 * rng and bull \
                and c[k - 1] < o[k - 1]:
            return "tweezer"
    else:
        if bear and c[k - 1] > o[k - 1] and c[k] <= o[k - 1] \
                and o[k] >= c[k - 1]:
            return "engulfing"
        if up_wick >= 2 * max(body, 1e-12) and (h[k] - c[k]) / rng >= 0.6:
            return "pin"
        if c[k - 2] > o[k - 2] and abs(c[k - 1] - o[k - 1]) <= \
                0.3 * abs(c[k - 2] - o[k - 2]) and bear and \
                c[k] < (o[k - 2] + c[k - 2]) / 2:
            return "star"
        if body <= 0.1 * rng and up_wick >= 0.6 * rng:
            return "doji_reject"
        if all(c[k - j] < o[k - j] for j in range(3)) and \
                c[k] < c[k - 1] < c[k - 2]:
            return "three"
        if h[k - 1] <= h[k - 2] and lo[k - 1] >= lo[k - 2] and \
                c[k] < lo[k - 1]:
            return "inside_break"
        if abs(c[k - 1] - o[k - 1]) <= 0.5 * abs(c[k - 2] - o[k - 2]) \
                and c[k - 2] > o[k - 2] and bear and c[k] < lo[k - 1]:
            return "harami"
        if abs(h[k] - h[k - 1]) <= 0.1 * rng and bear \
                and c[k - 1] > o[k - 1]:
            return "tweezer"
    return None


def candle_marginal(m15, triggers):
    """Confirmation-stage marginal per pattern family.
    triggers: market_maker Trigger list (bar, dir, stop...)."""
    by_family, any_conf, trig_only_same, trig_only_all = {}, [], [], []
    # Sound check FIRST (round8): junk crashed on the column
    # reads above the guard that was meant to refuse it.
    if not sound_ohlc_frame(m15):
        return by_family, any_conf, trig_only_same, trig_only_all
    o = m15["open"].to_numpy(float); h = m15["high"].to_numpy(float)
    lo = m15["low"].to_numpy(float); c = m15["close"].to_numpy(float)
    atr = atr_series(h, lo, c)
    _seen_trig = set()
    try:
        triggers = list(triggers) if triggers is not None else []
    except Exception:  # noqa: BLE001
        triggers = []
    for t in triggers[:100_000]:
        i, d, stop = (getattr(t, "index", None),
                      _exact_dir(getattr(t, "direction", None)),
                      _finite_pos(getattr(t, "stop", None)))
        if d == 0 or stop is None or type(i) is not int \
                or not clean_text(getattr(t, "kind", None)) \
                or i < 0 \
                or i >= len(m15) - 2 or not np.isfinite(atr[i]) \
                or atr[i] <= 0 or _finite_pos(c[i]) is None \
                or (c[i] - stop) * d <= 0:
            continue
        if any(si == i and sd == d and abs(ss - stop) <= 0.05
               for si, sd, ss in _seen_trig):
            continue
        _seen_trig.add((i, d, stop))
        trig_only_all.append((i, d, stop, t.kind))
        # sequence: pattern completes while setup valid — dies on
        # close beyond stop or move already paid 1R from trigger close
        risk = (c[i] - stop) * d
        if risk <= 0:
            continue
        found = None
        # Confirmation is a stage AFTER the trigger bar,
        # not the same close (play6b).
        for k in range(i + 1, min(len(m15) - 1, i + 41)):
            if k > i:
                if d > 0 and c[k] < stop or d < 0 and c[k] > stop:
                    break
                if d * (c[k] - c[i]) >= 1.0 * risk:
                    break
            pat = _pattern_arrays(o, h, lo, c, k, d)
            if pat:
                found = (k, pat)
                break
        if found:
            k, pat = found
            trade = (k, d, stop, pat)
            by_family.setdefault(pat, []).append(trade)
            any_conf.append(trade)
            trig_only_same.append((i, d, stop, t.kind))
    return by_family, any_conf, trig_only_same, trig_only_all


# ------------------------------------------------------------ chart patterns
def chart_pattern_trades(h1, h4):
    """Breakout entries on H1. Returns dict variant -> trades (h1 bars)."""
    if not _frame_ok(h1, "H1"):
        return {}
    h4_ok = _frame_ok(h4, "H4") and (
        pd.DatetimeIndex(h4["time"]).tz is None) == (
        pd.DatetimeIndex(h1["time"]).tz is None)
    h = h1["high"].to_numpy(float); lo = h1["low"].to_numpy(float)
    c = h1["close"].to_numpy(float)
    atr = atr_series(h, lo, c)
    sw = swings(h, lo, w=3)
    highs = [(i, p) for i, p, k in sw if k > 0]
    lows = [(i, p) for i, p, k in sw if k < 0]
    bias4 = asof_series(h4, direction_series(h4).astype(float),
                        "H4", h1["time"]) if h4_ok \
        else np.full(len(h1), np.nan)
    if h4_ok:
        bias4 = np.array(bias4, dtype=float, copy=True)
        bias4[~_asof_age_ok(h4, "H4", h1["time"])] = np.nan
    out = {}
    fired = set()  # (pattern, swing idx) once

    def add(name, i, d, stop):
        if i < 60 or _exact_dir(d) == 0 \
                or not np.isfinite(atr[i]) or atr[i] <= 0 \
                or _finite_pos(stop) is None \
                or _finite_pos(c[i]) is None \
                or (c[i] - stop) * d <= 0 \
                or abs(c[i] - stop) < 0.3 * atr[i]:
            return
        out.setdefault(name, []).append((i, d, stop, name))
        if bias4[i] == d:
            out.setdefault(name + "_bias", []).append((i, d, stop, name))

    for i in range(60, len(h1) - 1):
        if np.isnan(atr[i]):
            continue
        kh = [(j, p) for j, p in highs if j + 3 <= i]
        kl = [(j, p) for j, p in lows if j + 3 <= i]
        if len(kh) < 2 or len(kl) < 1:
            continue
        # double top/bottom: last two extremes within 0.25ATR,
        # neckline = intervening opposite swing, breakout close
        (j1, p1), (j2, p2) = kh[-2], kh[-1]
        neck = [p for j, p in kl if j1 < j < j2]
        if neck and abs(p1 - p2) <= 0.25 * atr[i] and \
                ("dt", j2) not in fired and c[i] < min(neck) <= c[i - 1]:
            fired.add(("dt", j2)); add("double_top", i, -1, max(p1, p2))
        (j1, p1), (j2, p2) = (kl[-2], kl[-1]) if len(kl) >= 2 \
            else ((0, 0.0), (0, 0.0))
        neck = [p for j, p in kh if j1 < j < j2] if len(kl) >= 2 else []
        if neck and abs(p1 - p2) <= 0.25 * atr[i] and \
                ("db", j2) not in fired and c[i] > max(neck) >= c[i - 1]:
            fired.add(("db", j2)); add("double_bottom", i, 1, min(p1, p2))
        # head & shoulders: three highs, middle highest by >0.3ATR,
        # shoulders within 0.5ATR; neckline break down (mirror inv)
        if len(kh) >= 3:
            (a, pa), (_b, pb), (e, pe) = kh[-3], kh[-2], kh[-1]
            necks = [p for j, p in kl if a < j < e]
            if necks and pb > pa + 0.3 * atr[i] and pb > pe + 0.3 * atr[i] \
                    and abs(pa - pe) <= 0.6 * atr[i] \
                    and ("hs", e) not in fired \
                    and c[i] < min(necks) <= c[i - 1]:
                fired.add(("hs", e)); add("head_shoulders", i, -1, pe)
        if len(kl) >= 3:
            (a, pa), (_b, pb), (e, pe) = kl[-3], kl[-2], kl[-1]
            necks = [p for j, p in kh if a < j < e]
            if necks and pb < pa - 0.3 * atr[i] and pb < pe - 0.3 * atr[i] \
                    and abs(pa - pe) <= 0.6 * atr[i] \
                    and ("ihs", e) not in fired \
                    and c[i] > max(necks) >= c[i - 1]:
                fired.add(("ihs", e)); add("inv_head_shoulders", i, 1, pe)
        # triangles / wedges / channel: trendlines through last two
        # swing highs and last two swing lows; breakout of either line
        (ha, pha), (hb, phb) = kh[-2], kh[-1]
        (la, pla), (lb, plb) = (kl[-2], kl[-1]) if len(kl) >= 2 \
            else ((0, 0.0), (0, 0.0))
        if hb > ha and lb > la and i - max(hb, lb) <= 30:
            def line(j0, p0, j1, p1, x):
                return p0 + (p1 - p0) * (x - j0) / max(j1 - j0, 1)
            up_line = line(ha, pha, hb, phb, i)
            dn_line = line(la, pla, lb, plb, i)
            slope_h = (phb - pha) / max(hb - ha, 1)
            slope_l = (plb - pla) / max(lb - la, 1)
            width = up_line - dn_line
            if 0.5 * atr[i] < width < 6 * atr[i]:
                converging = slope_h < slope_l
                if converging and c[i] > up_line >= c[i - 1] and \
                        ("tri_u", hb, lb) not in fired:
                    fired.add(("tri_u", hb, lb))
                    name = "wedge_break_up" if slope_h < 0 and slope_l < 0 \
                        else "triangle_break_up"
                    add(name, i, 1, dn_line)
                if converging and c[i] < dn_line <= c[i - 1] and \
                        ("tri_d", hb, lb) not in fired:
                    fired.add(("tri_d", hb, lb))
                    name = "wedge_break_dn" if slope_h > 0 and slope_l > 0 \
                        else "triangle_break_dn"
                    add(name, i, -1, up_line)
                if not converging and abs(slope_h - slope_l) < \
                        0.02 * atr[i] and c[i] > up_line >= c[i - 1] \
                        and ("ch_u", hb, lb) not in fired:
                    fired.add(("ch_u", hb, lb))
                    add("channel_break_up", i, 1, dn_line)
                if not converging and abs(slope_h - slope_l) < \
                        0.02 * atr[i] and c[i] < dn_line <= c[i - 1] \
                        and ("ch_d", hb, lb) not in fired:
                    fired.add(("ch_d", hb, lb))
                    add("channel_break_dn", i, -1, up_line)
        # flag: impulse leg >=2.5ATR in <=10 bars, then 4-12 bar
        # consolidation within 1ATR, breakout in impulse direction
        for d in (1, -1):
            for cons in (6, 10):
                a = i - cons
                if a < 12:
                    continue
                leg = d * (c[a] - c[a - 10])
                rng = h[a:i].max() - lo[a:i].min()
                if leg >= 2.5 * atr[i] and rng <= 1.2 * atr[i]:
                    edge = h[a:i].max() if d > 0 else lo[a:i].min()
                    brk = c[i] > edge if d > 0 else c[i] < edge
                    key = ("flag", d, a)
                    if brk and key not in fired:
                        fired.add(key)
                        stop = lo[a:i].min() if d > 0 else h[a:i].max()
                        add("flag", i, d, stop)
                    break
    return out


# ------------------------------------------------- internal/external struct
def structure_states(m15, m5, h1, h4):
    """Per M15 bar: external dir (H4 last BOS), internal dir (M15 last
    BOS), fractal alignment count of last-BOS dirs M5/M15/H1/H4."""
    def last_bos_dir(df, tf_minutes):
        ev = bos_events(df)
        dirs = np.zeros(len(df), dtype=int)
        cur = 0; ei = 0
        for i in range(len(df)):
            while ei < len(ev) and ev[ei][0] <= i:
                cur = ev[ei][1]; ei += 1
            dirs[i] = cur
        if tf_minutes == 15:
            return dirs
        tf = {5: "M5", 60: "H1", 240: "H4"}[tf_minutes]
        if tf_minutes < 15:  # M5 -> M15: last M5 BOS by M15 bar end
            end5 = (df["time"] + pd.Timedelta(minutes=5)).to_numpy()
            q = (m15["time"] + pd.Timedelta(minutes=15)).to_numpy()
            idx = np.searchsorted(end5, q, side="right") - 1
            out = np.zeros(len(m15), dtype=int)
            ok = idx >= 0; out[ok] = dirs[idx[ok]]
            return out
        return np.nan_to_num(
            asof_series(df, dirs.astype(float), tf, m15["time"])).astype(int)

    if not _frame_ok(m15, "M15"):
        n = len(m15) if type(m15) is pd.DataFrame else 0
        z = np.zeros(n, dtype=int)
        return z, z.copy(), z.copy()
    m15_naive = pd.DatetimeIndex(m15["time"]).tz is None

    def _usable(df, tf):
        return _frame_ok(df, tf) and (
            pd.DatetimeIndex(df["time"]).tz is None) == m15_naive

    ext = last_bos_dir(h4, 240) if _usable(h4, "H4") \
        else np.zeros(len(m15), dtype=int)
    internal = last_bos_dir(m15, 15)
    d5 = last_bos_dir(m5, 5) if _usable(m5, "M5") \
        else np.zeros(len(m15), dtype=int)
    d1 = last_bos_dir(h1, 60) if _usable(h1, "H1") \
        else np.zeros(len(m15), dtype=int)
    # A last-BOS direction from a dead feed is not alignment.
    # Own copies before writing (read-only/CoW safety).
    ext, d1, d5 = (np.array(a, copy=True) for a in (ext, d1, d5))
    if _usable(h4, "H4"):
        ext[~_asof_age_ok(h4, "H4", m15["time"])] = 0
    if _usable(h1, "H1"):
        d1[~_asof_age_ok(h1, "H1", m15["time"])] = 0
    if _usable(m5, "M5"):
        d5[~_asof_age_ok(m5, "M5", m15["time"])] = 0
    align = (np.sign(d5) + np.sign(internal) + np.sign(d1)
             + np.sign(ext))  # -4..+4
    return ext, internal, align
