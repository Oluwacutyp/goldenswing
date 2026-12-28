"""Multi-timeframe hierarchy earners (hierarchy lane 2026-12-12).

Owner correction: single-timeframe measurement called shapes dead
that were never measured the way a trader runs them.  Measured
predeclared (scripts/hierarchy_variants.py, real export, $0.24
spread, stop-first, sequenced HTF bias -> setup -> LTF trigger,
Heikin Ashi approaches included), five hierarchy shapes earned
(exp > 0, both halves > 0, n >= 30) and are registered live:

- ``macd_hier_m1``  MACD engine setups (engine-only) inside
  D1+H4 EMA200 bias, M1 BOS trigger sequence:
  +0.191R PF 1.36 n=144 halves +0.122/+0.261.  The MACD engine
  solo stays unregistered (-0.101R unified exits); in hierarchy
  it earns.
- ``cisd_ha_hier``  CISD setups, H4 Heikin Ashi bias, M5 HA
  trigger: +0.189R PF 1.39 n=50 halves +0.319/+0.059.
- ``cloud_hier_m1``  Ichimoku cloud-break setups, EMA bias,
  M1 BOS trigger: +0.319R PF 1.67 n=37 halves +0.497/+0.152.
- ``cloud_ha_hier``  cloud-break, HA bias + HA trigger:
  +0.192R PF 1.39 n=30 halves +0.367/+0.019 (thin, named).
- ``fib_hier_m1``  fib-continuation setups (50-61.8% zone hold),
  EMA bias, M1 BOS trigger: +0.099R PF 1.18 n=86
  halves +0.126/+0.073.

- ``sweep_reversal_ha_hier``  gate-passing sweep_reversal
  setups, H4 HA bias + M5 HA trigger: +0.116R PF 1.25 n=36
  halves +0.065/+0.168 (deadcensus lane; solo -0.035R).
- ``ifvg_hier_m1``  M15 inversion-FVG setups, EMA bias, M1 BOS
  trigger: +0.316R PF 1.66 n=55 halves +0.436/+0.200
  (deadcensus lane; raw iFVG was the worst SMC trigger solo).
- ``rsi_div_counter_m1``  M15 RSI-divergence setups against
  D1+H4 EMA200 bias (fade the HTF extension), M1 BOS trigger
  in the trade direction: +0.250R PF 1.50 n=119 halves
  +0.245/+0.256 (deadcensus lane; divergence was never
  measured in any record before).
- ``stochrsi_hier_m1``  M15 StochRSI 80/20 cross setups, EMA
  bias, M1 BOS trigger: +0.291R PF 1.60 n=161 halves
  +0.188/+0.393 (deadcensus lane).

``fib_hier_m1`` target upgraded 2026-12-12 (deadcensus lane):
the 1.618 extension of the impulse leg on the same hierarchy
entries measured +0.280R PF 1.37 n=77 halves +0.226/+0.333 vs
1.5R control +0.099R — extension targets were dead on solo
entries, they earn on hierarchy entries.  Target at/behind
entry skips the trade (measured funnel).

Dead after hierarchy+HA measurement (named, not wired):
reaction, wedge, retracement_trap, v_reversal, fvg_limit
(non-H4), two_touch, ob_retest — no variant met the wire rule;
several positive-but-thin cells are in the lane record.

Pipeline is the measured one: bias from last closed HTF bar,
trigger within 4h of setup close, opposite BOS first kills,
close beyond stop before trigger kills, entry at trigger close
(M5 close for M1 triggers), stop = setup stop, target 1.5R,
timeout 288 M5 bars.  Live scan windows tail-limit the setup
frames (earner precedent); without threaded frames a producer
returns [] — hierarchy cannot be measured, never guessed.
"""
from __future__ import annotations

import hashlib
import math
from types import MappingProxyType
from typing import ClassVar

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..frame_identity import arrays_content_key, frame_content_key
from ..golden.detector import GoldenSignal
from ..heikin_ashi import heikin_ashi_arrays
from ..live.atr import atr_series
from .base import (
    Candidate,
    EngineContext,
    Playbook,
    _pin_ok_class,
    _plain_copy,
    sound_ohlc_frame,
    sound_spread,
    without_junk_aux,
)
from .common import _float_array
from .inversion import InversionPlaybook
from .macd_momentum import MacdMomentumPlaybook
from .market_maker import gen_triggers
from .owner_method import Trigger, bos_events, bos_events_levels, simulate, swings
from .owner_shape import SLEEVE_BASE_SCORE, OwnerShapePlaybook, floor_legs
from .qm_m5 import QMM5Playbook
from .signal_sanity import (
    _pinned_machinery,
    clean_text,
    facts_keys_ok,
    frame_meta_ok,
    frame_scale_ok,
    safe_echo,
    safe_error_text,
    scale_coherent,
    secret_free_facts,
    snapshot_signal,
)
from .strategy_breadth import ichimoku_trades
from .sweep_reversal import SweepReversalPlaybook

TF_MIN = MappingProxyType({"M1": 1, "M5": 5, "M15": 15,
                           "H1": 60, "H4": 240, "D1": 1440})
_TIMEOUT = 288
_TRIGGER_KINDS = ("m1_bos", "m5_bos", "ha_m5", "setup_close",
                  "m1_bos_close", "m1_bos_retest")
_BIAS_KINDS = ("ema", "ha", "ema_counter", "h4_ema")
_SHAPES = ("macd", "cisd", "cloud", "fib", "ifvg", "bpr",
           "eqraid", "divergence", "stochrsi")


def heikin_ashi(df):
    """Shared seam (goldenswing/heikin_ashi.py): a corrupt bar
    reads absent and the recursion reseeds — it used to poison
    every later HA bar in the frame.  Only STRUCTURAL junk
    (not a frame, missing/duplicate OHLC columns, bool/text/
    complex dtypes) reads all-absent here; per-bar corruption
    is the seam's job.  Gating on sound_ohlc_frame (every bar
    possible) re-poisoned the whole frame for one bad bar —
    the exact death the seam exists to end (battery36)."""
    cols = list(df.columns) if type(df) is pd.DataFrame else []
    if type(df) is not pd.DataFrame or any(
            cols.count(col) != 1
            or pd.api.types.is_bool_dtype(df[col].dtype)
            or pd.api.types.is_complex_dtype(df[col].dtype)
            or not pd.api.types.is_numeric_dtype(df[col].dtype)
            for col in ("open", "high", "low", "close")):
        try:
            n = len(df)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk frame absent
            n = 0
        if type(n) is not int or not 0 <= n <= 10_000_000:
            n = 0
        return tuple(np.full(n, np.nan) for _ in range(4))
    return heikin_ashi_arrays(
        df["open"].to_numpy(float), df["high"].to_numpy(float),
        df["low"].to_numpy(float), df["close"].to_numpy(float))


_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)


def _exact_dir(value) -> int:
    # Exact types only: an int subclass stored as 2 whose
    # __eq__ answers for 1 minted direction 2; a float
    # subclass stored negative whose __float__ answers
    # 4000 minted a price (census7a).  Decimal/Fraction
    # dress is not a declared side/price either.
    if type(value) is int:
        return value if value in (1, -1) else 0
    if type(value) is float:
        return int(value) if value in (1.0, -1.0) else 0
    if type(value) not in _EXACT_NUMBERS:
        return 0
    out = float(value)
    return int(out) if out in (1.0, -1.0) else 0


def _finite_pos(value) -> float | None:
    # Price/R scale cap + overflow refusal (round10): a
    # huge exact int crashed float() out of the setup loop,
    # and 1e308 geometry overflowed every ratio downstream.
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return None
    return out if math.isfinite(out) \
        and 1e-12 < out <= 10 ** 7 else None


def _norm(df):
    """A scannable frame or None: sound OHLC (finite, positive,
    possible bars, never bool/text) and strictly increasing
    bar-open times.  Junk threaded frames are absent, never a
    crash and never a fabricated candidate (play5b audit)."""
    df = without_junk_aux(df)
    if df is None or not sound_ohlc_frame(df) or len(df) == 0:
        return None
    try:
        if "time" in df.columns:
            if list(df.columns).count("time") != 1:
                return None
            if pd.api.types.is_datetime64_any_dtype(df["time"]) \
                    and type(df.index) is pd.RangeIndex \
                    and df.index.start == 0 and df.index.step == 1 \
                    and len(df.index) == len(df):
                # perf16: already-normalized frame (the live
                # threaded shape) — copy only, no DatetimeIndex
                # rebuild / __setitem__ / reset_index round-trip.
                # Clock validation below is identical (asi8).
                asi8 = df["time"].array.asi8
                if len(asi8) and (
                        (asi8 == np.iinfo(np.int64).min).any()
                        or (np.diff(asi8) <= 0).any()):
                    return None
                return df.copy()
            times = pd.DatetimeIndex(
                pd.to_datetime(df["time"], utc=True)) \
                if not pd.api.types.is_datetime64_any_dtype(
                    df["time"]) else pd.DatetimeIndex(df["time"])
            out = df.copy()
            out["time"] = times
            # perf23a: reset_index(drop=True) copied the
            # whole frame again per earner per close; the
            # RangeIndex it mints is this assignment.
            out.index = pd.RangeIndex(len(out))
        else:
            if not isinstance(df.index, pd.DatetimeIndex):
                return None
            out = df.copy()
            out["time"] = pd.DatetimeIndex(df.index)
            out.index = pd.RangeIndex(len(out))
    except (TypeError, ValueError, OverflowError):
        return None
    times = pd.DatetimeIndex(out["time"])
    if times.hasnans or not times.is_monotonic_increasing \
            or times.has_duplicates:
        return None
    return out


def _spacing_ok(tf: str, df, end_ns=None) -> bool:
    """The frame's bar spacing must actually BE ``tf``: a D1
    frame threaded as H4 is read as closed 20h before it closes
    (lookahead), an M5 frame as H4 makes EMA200 a 1000-minute
    read.  Median spacing is the TF (weekend/holiday gaps are
    the minority); no bar may start inside the previous bar's
    span.  Unverifiable (too short) is refused."""
    if type(tf) is not str or tf not in TF_MIN \
            or df is None or len(df) < 3:
        return False
    # perf17b: a prepped frame's end_ns diffs are its time
    # diffs (the TF offset cancels); median computed once.
    if end_ns is not None and len(end_ns) == len(df):
        diffs = np.diff(end_ns) / 60e9  # minutes
    else:
        times = pd.DatetimeIndex(df["time"])
        diffs = np.diff(times.asi8) / 60e9  # minutes
    want = float(TF_MIN[tf])
    med = np.median(diffs)
    return bool(med >= 0.98 * want and med <= 1.02 * want
                and diffs.min() >= 0.5 * want)


#: A bias bar older than its TF + a long weekend/holiday is a
#: dead feed, not a bias: refuse rather than trade on it.
_STALE_EXTRA = np.timedelta64(96, "h")


def _stamp_ns(t):
    """(ns instant, aware) for an exact Timestamp/datetime64,
    else None — the caller keeps the original object-clock
    path for anything else.  Aware stamps read as UTC ns,
    naive as wall ns; mixing the two is never converted here,
    callers compare awareness first (mixed clocks refuse
    upstream, exactly as the object comparisons raised)."""
    if type(t) is pd.Timestamp:
        return t.value, t.tzinfo is not None
    if type(t) is np.datetime64:
        try:
            return int(np.datetime64(t, "ns").astype(np.int64)), \
                False
        except (ValueError, OverflowError):
            return None
    return None


class _F:
    """Frame with bar-end times, EMA200, Heikin Ashi."""

    def __init__(self, tf, df):
        self.tf = tf
        # Own snapshot (round12): the prep is cached/shared,
        # so aliasing the caller's frame let a later in-place
        # edit rewrite df under stale arrays/EMA/HA.
        self.df = df.copy(deep=True)
        df = self.df
        self.end = (df["time"]
                    + pd.Timedelta(minutes=TF_MIN[tf])).to_numpy(
                        copy=True)
        # perf17b: bar ends also as int64 ns.  A tz-aware
        # frame's ``end`` is an object array of Timestamps, so
        # every per-setup searchsorted/fresh check paid object
        # comparisons (the _bias_ok residual); the int64 clock
        # orders identically.  Only an aware datetime clock
        # earns it — object/text/NaT clocks keep end_ns None
        # and every reader falls back to ``end``.  Naive
        # frames keep the old path whole: their datetime64
        # ``end`` searchsorted against a Timestamp raises
        # (fail-closed upstream), and quietly making naive
        # scans produce candidates would be a behaviour
        # change, not a perf fix.
        self.end_ns = None
        self.end_aware = None
        self._key = None
        try:
            dtype = df["time"].dtype
            if pd.api.types.is_datetime64_any_dtype(dtype):
                if getattr(dtype, "unit", None) == "ns" or \
                        dtype == np.dtype("datetime64[ns]"):
                    asi8 = df["time"].array.asi8
                else:
                    asi8 = pd.DatetimeIndex(
                        df["time"]).as_unit("ns").asi8
                if getattr(dtype, "tz", None) is not None \
                        and not (asi8
                                 == np.iinfo(np.int64).min).any():
                    self.end_ns = asi8 + TF_MIN[tf] * 60_000_000_000
                    self.end_aware = True
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - object clock stays
            self.end_ns = None
            self.end_aware = None
        # Copies, never views: the prep is cached and shared
        # across earners, so a later in-place edit of the source
        # frame must not rewrite cached bars under a stale
        # EMA/HA (cache-identity lane).
        self.o, self.h, self.lo, self.c = [
            df[x].to_numpy(float, copy=True)
            for x in ("open", "high", "low", "close")]
        self.ema200 = pd.Series(self.c).ewm(
            span=200, adjust=False).mean().to_numpy()
        self.ha = heikin_ashi(df)
        # Frozen (round12): cached prep arrays are shared
        # across earners; one caller's in-place edit must
        # not poison every later scan.
        for _arr in (self.o, self.h, self.lo, self.c,
                     self.ema200, self.end, self.end_ns,
                     *(self.ha or ())):
            if isinstance(_arr, np.ndarray):
                _arr.setflags(write=False)

    def closed_idx(self, t):
        stamp = _stamp_ns(t)
        if stamp is not None and self.end_ns is not None \
                and stamp[1] == self.end_aware:
            return int(np.searchsorted(
                self.end_ns, stamp[0], side="right")) - 1
        return int(np.searchsorted(self.end, t, side="right")) - 1


# -- shared frame-prep cache (perf lane 2026-12-12) ----------------
# Every hierarchy earner is a fresh instance on every close, and
# each rebuilt identical _F frames (EMA200 + Heikin Ashi over up
# to 10k M5 bars), identical M1/M5 BOS events, and identical
# candle-taxonomy scans — 39 earners, same frames, same close.
# Cache keyed by a content hash of time+OHLC (a revised forming
# bar changes the hash, so no stale prep can be served), bounded
# so memory stays flat on the 2GB box.  Cached objects are only
# ever read by the setup collectors.
_PREP_CACHE: dict = {}
_PREP_CACHE_MAX = 32
# perf18: per-kind budgets.  One shared pool of 32 thrashed
# inside a single scan (~54 distinct keys: F x6, bos x2,
# atr, ind x23, candle x17) — a same-frames rescan
# recomputed ind 23/23 and candle 17/17, and every M5
# close's new F/bos/atr keys evicted the M15/H1 collector
# entries that should live 15-60min.  Frame preps are the
# large entries (~1MB M5) and stay tight; setup lists are
# small and get room.  Unknown kinds keep the old pool
# size.  Exact-content keys: retaining a hit cannot
# change an output.
_PREP_CACHE_BUDGETS = {
    "F": 16, "bos": 16, "bos_levels": 16, "atr": 16,
    "ind": 128, "candle": 128,
    # perf19b: registry-base setup lists (QM trio / sweep /
    # inversion / owner_shape) — small tuple lists, one entry
    # per distinct content key; 32 covers several closes of
    # every registry earner without evicting frame preps.
    "registry": 32,
    # perf20b: per-frame spacing verdicts (median of up to
    # 30k diffs, re-run by every earner every close).
    "spacing": 64,
    # perf22a: _frame_sound verdicts (EMA200 + HA + sound
    # re-derivation per collector call, cache hits included).
    "frame_sound": 64,
    # perf23b: plain M15 collector setup lists (fib/bpr/
    # eqraid/ifvg/divergence/stochrsi) — small tuple lists.
    "plain": 64,
}


def _frame_key(tf, df):
    # Content identity seam: index, time-column dtype (tz) and
    # OHLC values.  The old hand hash missed the tz, so a naive
    # and an aware frame with the same wall stamps collided.
    # perf15: tick_volume rides the key when present — setup
    # collectors read it off _F.df (vwap/poc/obv), so a
    # volume-only revision serving the cached _F was stale
    # volume under a fresh-looking frame.
    cols = ("time", "open", "high", "low", "close") + tuple(
        c for c in ("tick_volume", "volume")
        if isinstance(df, pd.DataFrame)
        and c in df.columns)
    key = frame_content_key(df, columns=cols)
    return (tf, key) if key is not None else None


def _prep_seal(key, val):
    # Perf16 sealed cache: a plain planted entry (or a real
    # entry copied under another key) carries no valid
    # key-bound checksum and recomputes instead of serving
    # a planted verdict/setup list.
    return (hashlib.blake2b(
        repr(key).encode() + str(id(val)).encode(),
        digest_size=16).digest(), val)


def _prep_hit(key):
    entry = _PREP_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[0]) is bytes and entry[0] == \
            hashlib.blake2b(
                repr(key).encode()
                + str(id(entry[1])).encode(),
                digest_size=16).digest():
        return entry[1]
    return None


# Perf18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# perf stems (direction/side/entry/frame/cache/prep/
# bar/tick/quote/bid/ask/balance/equity/leverage/
# login/halted/offline/close/open/live/demo/
# connected/healthy/ok/confirmed/filled/fresh/
# signal/level/zone/trend/verdict/owner/mirror/
# identity/status/clearance/qualified/eligible) and
# charts/config/journal/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_PER18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_PER18_STEM = frozenset((
    "side", "frame", "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask", "balance", "equity",
    "leverage", "login", "offline", "complete",
    "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_PER18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "framenotsound",
    "cachenotsound", "zonenotfresh", "directionisvoid",
    "donotcache", "cacheisdead", "frameisdead"))
_PER18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead")
_PER18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PER18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_PER18_HONEST_PAIR = _PER18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_PER18_HONEST_PAIR = _PER18_HONEST_PAIR | frozenset(
    (a, s) for a in _PER18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PER18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_PER18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _per18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _per18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _per18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _per18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _per18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_PER18_FOLD))
            out.add(decoded.translate(
                _PER18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _per18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _per18_dechunk(token):
        for word in _per18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _per18_dechunk(word):
                for word2 in _per18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _per18_transforms(low):
            out.add(word)
    return out


def _per18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PER18_MORSE for p in parts):
            return "".join(_PER18_MORSE[p] for p in parts)
    return ""


def _per18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PER18_AUTH and b in _PER18_STEM
                    and (a, b) not in _PER18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PER18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PER18_STEM and (
                        a, rest) not in _PER18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _PER18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _PER18_DISSENT
                or compact in _PER18_DISSENT
                or any(p in reading
                       for p in _PER18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PER18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PER18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _per18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _per18_bad_core(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _per18_judge_reading(
            low, True, prose, secret_only)
    if _per18_extra_bad(text, prose, secret_only):
        return True
    if _per18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _per18_morse_reading(_morse_head)
    if morse and _per18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _per18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _per18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _per18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_per18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _per18_transforms(
                            word.lower()):
                        if _per18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _per18_transforms_case(
                        cand_body):
                    for word in _per18_decodes(twin):
                        if _per18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _per18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _per18_transforms(body):
                    for word in _per18_decodes(twin):
                        if _per18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _per18_token_readings(label):
            if _per18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _per18_token_readings(_head):
            if _reading in _PER18_SECRET or \
                    _per18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_per18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PER18_AUTH
                        and _uread[i + 1] & _PER18_STEM
                        and any(
                            (a, b) not in _PER18_HONEST_PAIR
                            for a in _uread[i] & _PER18_AUTH
                            for b in _uread[i + 1]
                            & _PER18_STEM)):
                    return True
                if not prose and _uread[i] & _PER18_SECRET \
                        and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_per18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PER18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PER18_AUTH
                    and tails & _PER18_STEM):
                _auth18 = heads & _PER18_AUTH
                _stem18 = tails & _PER18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth18
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem18
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PER18_HONEST_PAIR
                        for a in _auth18 for b in _stem18):
                    return True
            if not secret_only and any(
                    h + t in _PER18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _PER18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PER18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _per18_token_readings(tokens[0]):
            if reading != low and _per18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _per18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_PER18_SKEL = {}
for _w in (_PER18_AUTH | _PER18_STEM | _PER18_DISSENT
           | _PER18_SECRET):
    _sk = _per18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _PER18_SKEL and _PER18_SKEL[_sk] != _w:
            _PER18_SKEL[_sk] = ""
        else:
            _PER18_SKEL[_sk] = _w
_PER18_SKEL = {k: v for k, v in _PER18_SKEL.items() if v}
_PER18_VOCAB = (_PER18_AUTH | _PER18_STEM
                | _PER18_DISSENT | _PER18_SECRET)


def _per18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _PER18_VOCAB or not word.isalpha():
        return ""
    hit = _PER18_SKEL.get(word, "")
    if hit and len(word) >= 3:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _PER18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _PER18_VOCAB:
            return cand
    return ""


def _per18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _per18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _PER18_MORSE for p in norm):
            return "".join(_PER18_MORSE[p] for p in norm)
    return ""


def _per18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _per18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _per18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _per18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _per18_codepoint_readings(token):
        out.add(word)
    morse = _per18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _per18_chunkrev_bodies(token):
        for word in _per18_decodes(body):
            out.add(word.lower())
            for word2 in _per18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _per18_dechunk(token):
        for word in _per18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _per18_transforms_case(cand):
                for word in _per18_decodes(twin):
                    out.add(word.lower())
    return out


def _per18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_per18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _PER18_DISSENT | _PER18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _per18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _PER18_DISSENT | _PER18_SECRET)
                    else "note" for w in collapsed]
            if _per18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _per18_codepoint_readings(text):
        if _per18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_per18_codepoint_readings(head))
            heads.add(_per18_morse18_reading(head))
            heads |= _per18_token_extra(head.strip())
            heads |= _per18_token_readings(head.strip())
            if heads & _PER18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _per18_morse18_reading(text)
    if morse and _per18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _per18_codepoint_readings(head.strip())
                    or _per18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _PER18_AUTH                         and tail.lower() not in _PER18_STEM:
                    _heads = _per18_token_readings(
                        head.strip())
                    _tails = _per18_token_readings(
                        tail.strip())
                    if any(
                            a in _PER18_AUTH
                            and b in _PER18_STEM
                            and (a, b) not in
                            _PER18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _per18_token_extra(head.strip())
            heads |= set(_per18_codepoint_readings(head))
            tails = _per18_token_extra(tail.strip())
            tails |= set(_per18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _PER18_AUTH and b in _PER18_STEM
                   and (a, b) not in _PER18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _PER18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _per18_chunkrev_bodies(text):
        for word in _per18_decodes(body):
            if _per18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _per18_decodes(word):
                if _per18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _per18_transforms_case(body):
                for word in _per18_decodes(twin):
                    if _per18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


_PER18_AUTH18 = ("decreed", "ordained", "blessed",
                 "anointed", "canonized", "enshrined",
                 "promulgated", "gazetted",
                 "countersigned", "sworn",
                 "underwritten", "guaranteed",
                 "warranted", "crowned", "enthroned",
                 "initialled", "pledged", "bonded")
_PER18_CACHE = {}


def _per18_gate(text):
    low = text.lower()
    import re as _re
    stripped = text.strip()
    if any(a in low for a in _PER18_AUTH18):
        return True
    if stripped == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            return any(
                s in _PER18_VOCAB
                or _per18_word_variant(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in _PER18_VOCAB
                    for x in _per18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            return any(
                s in _PER18_VOCAB
                or _per18_word_variant(s)
                or (len(s) >= 4 and any(
                    x in _PER18_VOCAB
                    for x in _per18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PER18_AUTH or word in _PER18_SECRET \
                or word in _PER18_DISSENT:
            return True
        if _per18_word_variant(word):
            return True
        if len(word) >= 4:
            return any(
                t in _PER18_VOCAB
                for t in _per18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body: a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    if len(stripped) >= 6 and stripped.isalnum() and \
            sum(c.isupper() for c in stripped) >= 3 and \
            sum(c.islower() for c in stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _per18_word_variant(low.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PER18_AUTH18):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PER18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return bool(_re.fullmatch(
        r"[a-z](?: [a-z]){2,}", low.strip()))


def _per18_bad(text, prose=False, secret_only=False):
    """Round18 dress judge (perf18): mixed ~*# seams,
    varying width, chunk-reversed bodies, transform-of-
    encoded, qp/hexpair/0x/codepoint, doubled/skeleton/
    pig-latin/letter-spaced dress, morse new separators,
    authority-18 synonyms beside perf stems.
    Marker-gated and sealed-memoised for the hot path;
    honest telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _per18_gate(text):
        return False
    key = (text, prose, secret_only)
    entry = _PER18_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _PER18_CACHE[key] = _PER18_CACHE.pop(key)
        return entry[0]
    verdict = _per18_bad_core(text, prose, secret_only)
    if secret_only and not verdict:
        # Authority-dressed secret assignment
        # (decreed_pass=..., <dressed decreed>_pass=...)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = (text.strip().rsplit("=", 1)[0]
                 if "=" in text
                 else text.strip().split(":", 1)[0])
        _parts = [t for t in _head.split("_") if t]
        if len(_parts) >= 2 and _parts[-1].lower()                 in _PER18_SECRET and (
                _per18_bad_core(_head)
                or any(
                    (_per18_token_readings(t)
                     | _per18_token_extra(t)
                     | {_per18_word_variant(t.lower())})
                    & _PER18_AUTH
                    for t in _parts[:-1])):
            verdict = True
    while len(_PER18_CACHE) >= 8192:
        _PER18_CACHE.pop(next(iter(_PER18_CACHE)))
    _PER18_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict


def _per18_dressed_identity(text):
    """Dressed stem/dissent identity (perf18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a stem or dissent phrase is that identity in
    dress, even with no authority word beside it.  A
    plain exact name (direction, registry names,
    timestamps) reads as itself."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _per18_bad(text):
        return True
    plain = text.strip().lower()
    if plain in _PER18_STEM or plain in _PER18_DISSENT:
        return False
    # Word-variant / letter-spaced stem alone
    # (doubled/skeleton/pig-latin d_i_r_e_c_t_i_o_n).
    _variant = _per18_word_variant(plain)
    if _variant in _PER18_STEM             or _variant in _PER18_DISSENT:
        return True
    import re as _re
    if _re.fullmatch(r"[a-z](?:[_\-.][a-z])+", plain):
        _joined = _re.sub(r"[^a-z]", "", plain)
        if _joined in _PER18_STEM                 or _joined in _PER18_DISSENT:
            return True
    # Transform-of-encoded / codepoint / chunk-reversed
    # stem alone: token readings land on the stem even
    # though the plain judge needs an authority twin.
    _extra = _per18_token_extra(text.strip())
    if _extra & _PER18_STEM or _extra & _PER18_DISSENT:
        return True
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        return False
    if _re.fullmatch(r"[a-z][a-z0-9_]*", plain) \
            and "_" in plain:
        return False
    morse = _per18_morse_reading(text.strip())
    if morse and (morse in _PER18_STEM
                  or morse.replace("_", "")
                  in _PER18_DISSENT):
        return True
    morse18 = _per18_morse18_reading(text.strip())
    if morse18 and (morse18 in _PER18_STEM
                    or morse18.replace("_", "")
                    in _PER18_DISSENT):
        return True
    frontier = [text.strip()] + _per18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            for word in _per18_decodes(cand):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PER18_STEM \
                        or compact in _PER18_DISSENT:
                    return True
                if _per18_bad_core(
                        word, prose=True,
                        secret_only=True):
                    return True
                nxt.append(word)
                nxt.extend(_per18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Perf17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside perf stems
# (direction/side/entry/frame/cache/prep/bar/tick/
# quote/bid/ask/balance/equity/leverage/login/
# halted/offline/close/open/live/demo/connected/
# healthy/ok/confirmed/filled/fresh/signal/level/
# zone/trend/verdict/owner/mirror/identity/status/
# clearance/qualified/eligible)
# and charts/config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_PER17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_PER17_STEM = frozenset((
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_PER17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_PER17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead")
_PER17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PER17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _PER17_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PER17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_PER17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _per17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out



def _per17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out



def _per17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _per17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_PER17_FOLD))
            out.add(decoded.translate(
                _PER17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _per17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _per17_dechunk(token):
        for word in _per17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _per17_dechunk(word):
                for word2 in _per17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _per17_transforms(low):
            out.add(word)
    return out



def _per17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PER17_MORSE for p in parts):
            return "".join(_PER17_MORSE[p] for p in parts)
    return ""



def _per17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PER17_AUTH and b in _PER17_STEM
                    and (a, b) not in _PER17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PER17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PER17_STEM and (
                        a, rest) not in _PER17_HONEST_PAIR:
                    return True
        # Negated dissent stands (perf16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _PER17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _PER17_DISSENT
                or compact in _PER17_DISSENT
                or any(p in reading
                       for p in _PER17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PER17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PER17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _per17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _per17_bad_core(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _per17_judge_reading(
            low, True, prose, secret_only)
    if _per17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _per17_morse_reading(_morse_head)
    if morse and _per17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _per17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _per17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _per17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_per17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _per17_transforms(
                            word.lower()):
                        if _per17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _per17_transforms_case(
                        cand_body):
                    for word in _per17_decodes(twin):
                        if _per17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _per17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _per17_transforms(body):
                    for word in _per17_decodes(twin):
                        if _per17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _per17_token_readings(label):
            if _per17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _per17_token_readings(_head):
            if _reading in _PER17_SECRET or \
                    _per17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_per17_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PER17_AUTH
                        and _uread[i + 1] & _PER17_STEM
                        and any(
                            (a, b) not in _PER17_HONEST_PAIR
                            for a in _uread[i] & _PER17_AUTH
                            for b in _uread[i + 1]
                            & _PER17_STEM)):
                    return True
                if not prose and _uread[i] & _PER17_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_per17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PER17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PER17_AUTH
                    and tails & _PER17_STEM):
                _auth17 = heads & _PER17_AUTH
                _stem17 = tails & _PER17_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PER17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _PER17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _PER17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PER17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _per17_token_readings(tokens[0]):
            if reading != low and _per17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False



_PER17_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped")
_PER17_CACHE = {}



def _per17_gate(text):
    low = text.lower()
    if any(c in text for c in ";|\u00a6\uff5c"):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PER17_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PER17_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    return bool(_re.search(
        r"[.\-]{2,}(?:[\s/_|;\u00a6\uff5c][.\-]+){2,}",
        text))



def _per17_bad(text, prose=False, secret_only=False):
    """Round17 dress judge (perf17): mixed seams, morse
    bars, authority synonyms beside perf stems.
    Marker-gated and sealed-memoised for the hot path;
    honest telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _per17_gate(text):
        return False
    key = (text, prose, secret_only)
    entry = _PER17_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _PER17_CACHE[key] = _PER17_CACHE.pop(key)
        return entry[0]
    verdict = _per17_bad_core(text, prose, secret_only)
    while len(_PER17_CACHE) >= 8192:
        _PER17_CACHE.pop(next(iter(_PER17_CACHE)))
    _PER17_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _per17_dressed_identity(text):
    """Dressed stem/dissent identity (perf17): a mixed-
    seam / morse-bar / double-codec spelling of a stem
    or dissent phrase is that identity in dress, even
    with no authority word beside it.  A plain exact
    name (direction, registry names, timestamps) reads
    as itself."""
    if type(text) is not str or not text             or len(text) > 512:
        return False
    if _per17_bad(text):
        return True
    plain = text.strip().lower()
    if plain in _PER17_STEM or plain in _PER17_DISSENT:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain)             and not any(c.isdigit() for c in plain):
        return False
    if _re.fullmatch(r"[a-z][a-z0-9_]*", plain)             and "_" in plain:
        return False
    morse = _per17_morse_reading(text.strip())
    if morse and (morse in _PER17_STEM
                  or morse.replace("_", "")
                  in _PER17_DISSENT):
        return True
    frontier = [text.strip()] + _per17_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            for word in _per17_decodes(cand):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PER17_STEM                         or compact in _PER17_DISSENT:
                    return True
                if _per17_bad_core(
                        word, prose=True,
                        secret_only=True):
                    return True
                nxt.append(word)
                nxt.extend(_per17_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


def _per17_key_bad(key):
    # Perf17: a round17-dressed cache identity (auth-
    # ority-17 / mixed-seam / morse-bar / punycode
    # stem) never mints or serves a sealed prep entry,
    # even correctly sealed; honest kinds, timeframes,
    # content hashes and registry names stand.
    if type(key) is str:
        return _per17_dressed_identity(key)
    if type(key) is tuple:
        return any(_per17_key_bad(part) for part in key)
    return False


def _per18_key_bad(key):
    # Perf18: a round18-dressed cache identity (auth-
    # ority-18 / mixed-seam / transform-of-encoded /
    # codepoint / word-variant stem) never mints or
    # serves a sealed prep entry, even correctly
    # sealed; honest kinds, timeframes, content
    # hashes and registry names stand.
    if type(key) is str:
        return _per18_dressed_identity(key)
    if type(key) is tuple:
        return any(_per18_key_bad(part) for part in key)
    return False


def _cached(key, build):
    if key is None or key[1] is None:
        return build()  # unhashable frame: fresh, never cached
    if _per17_key_bad(key) or _per18_key_bad(key):
        _PREP_CACHE.pop(key, None)
        return build()
    # key[1] is the (tf, content-hash) pair from _frame_key
    hit = _prep_hit(key)
    if hit is not None:
        # perf15 LRU: refresh recency; the old clear-all at
        # capacity evicted every warm frame/setup at once and
        # the next close rebuilt them all (cache thrash cliff
        # on the M1 clock, where each close mints new keys).
        _PREP_CACHE[key] = _PREP_CACHE.pop(key)
        return hit
    if key in _PREP_CACHE:
        _PREP_CACHE.pop(key, None)  # planted/unsealed entry
    # Evict the oldest entry OF THE SAME KIND only
    # (perf18 budgets above); other kinds' warm entries
    # are not this kind's to spend.
    kind = key[0]
    budget = _PREP_CACHE_BUDGETS.get(kind, _PREP_CACHE_MAX)
    same = [k for k in _PREP_CACHE if k[0] == kind]
    while len(same) >= budget:
        _PREP_CACHE.pop(same.pop(0))
    val = build()
    _PREP_CACHE[key] = _prep_seal(key, val)
    return val


def _prep_frame(tf, df):
    fk = _frame_key(tf, df)
    if fk is not None:
        hit = _prep_hit(("F", fk))
        if hit is not None and _frame_key(tf, hit.df) != fk:
            # Cache poison (round13): a caller mutating the
            # shared prep's df in place left frozen arrays
            # beside a rewritten chart for every later
            # earner.  Evict and rebuild from honest content.
            _PREP_CACHE.pop(("F", fk), None)
    f = _cached(("F", fk), lambda: _F(tf, df))
    if fk is not None:
        # perf17b: the content key rides the prep, so the
        # BOS/ATR caches below key off it instead of
        # re-hashing the whole frame per earner per close.
        f._key = fk
    return f


def _prep_bos(f: _F, fk=None):
    # fk is only passed by candidates() for a frame it has
    # just prepped in the same call (no mutation window);
    # a bare call re-hashes, so a df mutated after prep
    # still keys as its mutated content (cache-identity).
    if fk is None:
        fk = _frame_key(f.tf, f.df)
    # Copy out (round12): mutating the returned list must
    # not poison the shared cache.
    return list(_cached(("bos", fk), lambda: bos_events(f.df)))


def _prep_bos_levels(f: _F, fk=None):
    if fk is None:
        fk = _frame_key(f.tf, f.df)
    return list(_cached(("bos_levels", fk),
                        lambda: bos_events_levels(f.df)))


def _end_eq(tf, times, end):
    """Bar-end equality on the int64 clock (perf19b): True/False
    when exact, None to keep the original object-array compare.

    The rebuild + object equal was ~7ms of an 8.3ms cached
    collector call on M15 (~23ms on M5).  Exact-Timestamp ends
    compare by instant (asi8) identically — Timestamp equality
    IS instant equality — provided awareness matches the df
    clock (a naive end with the same wall stamps is not the
    aware end, and its asi8 would collide).  Anything else
    (junk, NaT, subclasses, mixed tz, non-ns clocks, overflow
    range) returns None and the caller runs the original path
    whole, verdict and exceptions unchanged."""
    try:
        if getattr(times.dtype, "unit", None) != "ns" \
                and times.dtype != np.dtype("datetime64[ns]"):
            return None
        offset = TF_MIN[tf] * 60_000_000_000
        asi8 = times.asi8
        if len(asi8) and int(asi8[-1]) \
                > np.iinfo(np.int64).max - offset:
            return None  # original path owns the overflow
        want = asi8 + offset
        aware = times.tz is not None
        if type(end) is pd.DatetimeIndex:
            if len(end) != len(times):
                return False
            if (getattr(end.dtype, "unit", None) != "ns"
                    and end.dtype != np.dtype("datetime64[ns]")) \
                    or (end.tz is not None) != aware:
                return None
            return bool(np.array_equal(end.asi8, want))
        if type(end) in (list, tuple) or (
                type(end) is np.ndarray and end.ndim == 1
                and end.dtype == object):
            if len(end) != len(times):
                return False
            if not all(type(x) is pd.Timestamp
                       and (x.tzinfo is not None) == aware
                       for x in end):
                return None
            return bool(np.array_equal(
                pd.DatetimeIndex(end).asi8, want))
        return None
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - original path decides
        return None


def _frame_sound_key(f, want_tf):
    """Exact content key for a _frame_sound verdict, or None
    to judge fresh (perf22a).  Every input the verdict reads
    rides the key: tf/want_tf, the df whole (index, column
    names/dtypes/values — aux included, sound_ohlc reads
    them), raw bytes+dtype+shape of o/h/lo/c/ema200/ha/
    end_ns, and the end clock.  Only an exact _F earns a
    key — a subclass property could answer differently per
    read — and any junk shape computes fresh, never a
    shared fallback.  A mutation of any input changes the
    hash and misses, so a forged EMA/HA/df beside a warm
    verdict still refuses."""
    if type(f) is not _F or type(want_tf) not in (str, type(None)) \
            or type(f.tf) is not str:
        return None
    try:
        arrays = [f.o, f.h, f.lo, f.c, f.ema200]
        ha = f.ha
        if ha is None:
            ha_marker = None
        elif type(ha) in (tuple, list) and len(ha) == 4:
            ha_marker = 4
            arrays.extend(ha)
        else:
            return None
        end_ns = f.end_ns
        if end_ns is not None:
            arrays.append(end_ns)
        digest = hashlib.blake2b(digest_size=16)
        for arr in arrays:
            if type(arr) is not np.ndarray \
                    or arr.dtype.kind not in "fiu":
                return None
            digest.update(
                f"{arr.dtype}:{arr.shape}:".encode())
            digest.update(np.ascontiguousarray(arr).tobytes())
        df_key = frame_content_key(f.df)
        end_key = _end_content_key(f.end)
        if df_key is None or end_key is None:
            return None
        # want_tf None and want_tf == tf judge identically
        # (the label check passes both ways); one entry.
        return (None if want_tf in (None, f.tf) else want_tf,
                f.tf, df_key, end_key, ha_marker,
                end_ns is not None, digest.hexdigest())
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unhashable: fresh
        return None


def _frame_sound(f, want_tf=None) -> bool:
    # perf22a: the verdict is a pure function of the exact
    # content keyed above, so a hit is the verdict the full
    # re-derivation would give — EMA200/HA/sound/spacing
    # were recomputed on every collector call (~0.1s per
    # M15 frame), including indicator/candle cache hits.
    key = _frame_sound_key(f, want_tf)
    if key is None:
        return _frame_sound_uncached(f, want_tf)
    return _cached(("frame_sound", key),
                   lambda: _frame_sound_uncached(f, want_tf))


def _frame_sound_uncached(f, want_tf=None) -> bool:
    """Collector input guard: finite positive possible bars
    that ARE the frame's df bars, on the labelled clock.
    A forged _F whose arrays disagreed with its df minted
    setups from bars the df never contained, at end times
    the df never claimed (round8).  A collector labelled
    M15/H1 fed another TF's frame reads a different clock
    as its setup clock (play7b)."""
    if want_tf is not None and (
            type(getattr(f, "tf", None)) is not str
            or f.tf != want_tf):
        return False
    try:
        o, h, lo, c = f.o, f.h, f.lo, f.c
        df, end = f.df, f.end
    except AttributeError:
        return False
    if not all(type(a) is np.ndarray and a.dtype.kind in "fiu"
               for a in (o, h, lo, c)) \
            or not len(o) == len(h) == len(lo) == len(c):
        return False
    if not len(c) or type(getattr(f, "tf", None)) is not str \
            or f.tf not in TF_MIN:
        return False
    lowest = np.minimum(np.minimum(o, h), np.minimum(lo, c))
    highest = np.maximum(np.maximum(o, h), np.maximum(lo, c))
    if not bool(np.isfinite(lowest.min())
                and np.isfinite(highest.max())
                and c.min() > 0
                and ((h >= lo) & (o >= lo) & (o <= h)
                     & (c >= lo) & (c <= h)).all()):
        return False
    if type(df) is not pd.DataFrame or len(df) != len(c) \
            or list(df.columns).count("time") != 1 \
            or not pd.api.types.is_datetime64_any_dtype(
                df["time"]) or not sound_ohlc_frame(df):
        return False
    for col, arr in (("open", o), ("high", h), ("low", lo),
                     ("close", c)):
        if not np.array_equal(
                df[col].to_numpy(float), np.asarray(arr, float)):
            return False
    times = pd.DatetimeIndex(df["time"])
    if times.hasnans or times.has_duplicates \
            or not times.is_monotonic_increasing:
        return False
    # Derived reads must be THIS frame's (round11): a forged
    # EMA200/HA/end_ns beside sound OHLC minted bias/setups
    # from a foreign chart.
    try:
        ema200 = getattr(f, "ema200", None)
        ha = getattr(f, "ha", None)
        end_ns = getattr(f, "end_ns", None)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil _F absent
        return False
    if type(ema200) is not np.ndarray \
            or ema200.dtype.kind not in "fiu" \
            or ema200.shape != c.shape:
        return False
    want_ema = pd.Series(np.asarray(c, float)).ewm(
        span=200, adjust=False).mean().to_numpy()
    if not np.allclose(np.asarray(ema200, float), want_ema,
                       rtol=1e-9, atol=1e-9, equal_nan=True):
        return False
    if ha is not None:
        try:
            ha_arrays = tuple(ha)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            return False
        if len(ha_arrays) != 4 or any(
                type(a) is not np.ndarray
                or a.dtype.kind not in "fiu"
                or a.shape != c.shape for a in ha_arrays):
            return False
        want_ha = heikin_ashi_arrays(
            np.asarray(o, float), np.asarray(h, float),
            np.asarray(lo, float), np.asarray(c, float))
        if any(not np.allclose(np.asarray(a, float), w,
                               rtol=1e-9, atol=1e-9,
                               equal_nan=True)
               for a, w in zip(ha_arrays, want_ha)):
            return False
    if end_ns is not None:
        if type(end_ns) is not np.ndarray \
                or end_ns.dtype.kind not in "iu" \
                or end_ns.shape != c.shape:
            return False
        want_ns = times.asi8 + TF_MIN[f.tf] * 60_000_000_000
        if not np.array_equal(
                np.asarray(end_ns, dtype=np.int64), want_ns):
            return False
    eq = _end_eq(f.tf, times, end)
    if eq is None:
        want_end = (times + pd.Timedelta(
            minutes=TF_MIN[f.tf])).to_numpy()
        try:
            end_arr = np.asarray(end)
        except (TypeError, ValueError):
            return False
        if end_arr.shape != want_end.shape \
                or not np.array_equal(end_arr, want_end):
            return False
    elif not eq:
        return False
    return _spacing_ok(f.tf, df)


def _sound_setups(rows):
    """Collector output gate: finite prices, stop on its own
    side of the setup price, real timestamp.  A NaN-ATR or
    wrong-side stop setup is absent, never a candidate
    geometry (play6b)."""
    out, seen = [], set()
    try:
        iterator = iter(rows)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - junk collector absent
        return []
    for _ in range(100_000):
        try:
            row = next(iterator)
        except StopIteration:
            break
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil iterator absent
            break
        try:
            # Exact row shape (round13): a subclass row
            # answers per read and a 6th column is a second
            # fact the plain copy silently dropped.
            if type(row) not in (list, tuple) \
                    or len(row) not in (4, 5):
                continue
            _t, d, stop, price = row[0], _exact_dir(row[1]), \
                _finite_pos(row[2]), _finite_pos(row[3])
            target = _finite_pos(row[4]) if len(row) > 4 else None
            has_target = len(row) > 4
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001,S112
            continue
        if type(_t) is not pd.Timestamp or pd.isna(_t):
            continue
        key = (_t.value, d, stop, price, target)
        if d and stop is not None and price is not None \
                and (not has_target or target is not None) \
                and price * 1e-9 < (price - stop) * d <= price \
                and (target is None
                     or price * 1e-9 < (target - price) * d
                     <= price) \
                and key not in seen:
            seen.add(key)
            # Plain copy (round11): caller mutation of the
            # accepted row must not rewrite the setup.
            plain = (_t, d, stop, price) + (
                (target,) if has_target else ())
            out.append(plain)
    return out


def _fib_setups_uncached(m15: _F):
    if not _frame_sound(m15, "M15"):
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    out, used = [], set()
    for a in range(len(sw)):
        for b in range(a + 1, min(a + 4, len(sw))):
            (ia, pa, ka), (ib, pb, kb) = sw[a], sw[b]
            if ka == kb or ib - ia > 24 or ib + 2 >= len(c):
                continue
            d = 1 if pb > pa else -1
            if abs(pb - pa) < 3 * atr[ib] or (ib, d) in used:
                continue
            lvl618 = pb - d * 0.618 * abs(pb - pa)
            lvl50 = pb - d * 0.50 * abs(pb - pa)
            for k in range(ib + 3, min(len(c), ib + 60)):
                if (c[k] - lvl618) * d < 0:
                    break
                if (lo[k] <= lvl50 if d > 0 else h[k] >= lvl50):
                    out.append((m15.end[k], d,
                                float(lvl618 - d * 0.1 * atr[k]),
                                float(c[k]),
                                float(pa + 1.618 * (pb - pa))))
                    used.add((ib, d))
                    break
    return _sound_setups(out)


def _bpr_setups_uncached(m15: _F):
    """M15 balanced price range (SMC-depth lane, predeclared):
    bullish FVG overlapped within 40 FVGs by a bearish FVG (or
    reverse); setup in the second FVG direction, stop beyond
    the first zone far edge + 0.25 ATR."""
    if not _frame_sound(m15, "M15"):
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    fvgs = []
    for i in range(2, len(c)):
        if lo[i] > h[i - 2]:
            fvgs.append((i, 1, h[i - 2], lo[i]))
        if h[i] < lo[i - 2]:
            fvgs.append((i, -1, h[i], lo[i - 2]))
    out = []
    for a in range(len(fvgs)):
        _i1, s1, lo1, hi1 = fvgs[a]
        for b in range(a + 1, min(a + 40, len(fvgs))):
            i2, s2, lo2, hi2 = fvgs[b]
            if s2 != -s1 and lo1 < hi2 and lo2 < hi1:
                stop = (lo1 - 0.25 * atr[i2]) if s2 > 0 \
                    else (hi1 + 0.25 * atr[i2])
                out.append((m15.end[i2], s2, float(stop),
                            float(c[i2])))
                break
    return _sound_setups(out)


def _eqraid_setups_uncached(m15: _F):
    """M15 equal highs/lows liquidity raid (SMC-depth lane):
    two fractal swings within 0.1 ATR, level swept with close
    back inside; setup against the raid."""
    if not _frame_sound(m15, "M15"):
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    # perf21a: sliding-window extremes — h[i] is the max
    # of its 7-bar window exactly when it equals the
    # window max (ties all count, as the slice scan did);
    # _frame_sound already proved finite bars.
    if len(c) > 6:
        win_h = np.lib.stride_tricks.sliding_window_view(
            h, 7).max(axis=1)
        win_lo = np.lib.stride_tricks.sliding_window_view(
            lo, 7).min(axis=1)
        hs = (np.flatnonzero(h[3:-3] == win_h) + 3).tolist()
        ls = (np.flatnonzero(lo[3:-3] == win_lo) + 3).tolist()
    else:
        hs, ls = [], []
    out = []
    for a in range(len(hs) - 1):
        i, j = hs[a], hs[a + 1]
        if abs(h[i] - h[j]) < 0.1 * atr[j] and j - i < 96:
            lvl = max(h[i], h[j])
            for k in range(j + 3, min(j + 96, len(c))):
                if h[k] > lvl and c[k] < lvl:
                    out.append((m15.end[k], -1,
                                float(h[k] + 0.25 * atr[k]),
                                float(c[k])))
                    break
    for a in range(len(ls) - 1):
        i, j = ls[a], ls[a + 1]
        if abs(lo[i] - lo[j]) < 0.1 * atr[j] and j - i < 96:
            lvl = min(lo[i], lo[j])
            for k in range(j + 3, min(j + 96, len(c))):
                if lo[k] < lvl and c[k] > lvl:
                    out.append((m15.end[k], 1,
                                float(lo[k] - 0.25 * atr[k]),
                                float(c[k])))
                    break
    return _sound_setups(out)


def _ifvg_setups_uncached(m15: _F):
    """M15 inversion FVG (deadcensus predeclared definition)."""
    if not _frame_sound(m15, "M15"):
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    out = []
    for i in range(2, len(c)):
        if h[i] < lo[i - 2]:
            top, bot = lo[i - 2], h[i]
            for k in range(i + 1, min(len(c), i + 49)):
                if c[k] > top:
                    out.append((m15.end[k], 1, float(bot),
                                float(c[k])))
                    break
                if c[k] < bot:
                    break
        elif lo[i] > h[i - 2]:
            top, bot = lo[i], h[i - 2]
            for k in range(i + 1, min(len(c), i + 49)):
                if c[k] < bot:
                    out.append((m15.end[k], -1, float(top),
                                float(c[k])))
                    break
                if c[k] > top:
                    break
    return _sound_setups(out)


def _rsi14(c):
    d = np.diff(c, prepend=c[0])
    up = np.where(d > 0, d, 0.0)
    dn = np.where(d < 0, -d, 0.0)
    au = pd.Series(up).ewm(alpha=1 / 14, adjust=False).mean()
    ad = pd.Series(dn).ewm(alpha=1 / 14, adjust=False).mean()
    return (100 - 100 / (1 + au / ad.replace(0, np.nan))
            ).to_numpy()


def _divergence_setups_uncached(m15: _F):
    """M15 RSI divergence at fractal swings (deadcensus)."""
    if not _frame_sound(m15, "M15"):
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    r = _rsi14(c)
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    out = []
    for a in range(len(sw)):
        for b in range(a + 1, len(sw)):
            (ia, pa, ka), (ib, pb, kb) = sw[a], sw[b]
            if ib - ia > 60:
                break
            if ka != kb or ib - ia < 5 or ib + 2 >= len(c):
                continue
            k = ib + 2
            if ka == 1 and pb > pa and r[ib] < r[ia]:
                out.append((m15.end[k], -1,
                            float(pb + 0.1 * atr[k]),
                            float(c[k])))
            elif ka == -1 and pb < pa and r[ib] > r[ia]:
                out.append((m15.end[k], 1,
                            float(pb - 0.1 * atr[k]),
                            float(c[k])))
    return _sound_setups(out)


def _stochrsi_setups_uncached(m15: _F):
    """M15 StochRSI cross down 80 / up 20 (deadcensus)."""
    if not _frame_sound(m15, "M15"):
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    r = pd.Series(_rsi14(c))
    mn = r.rolling(14).min()
    mx = r.rolling(14).max()
    stoch = (r - mn) / (mx - mn).replace(0, np.nan) * 100
    k = stoch.rolling(3).mean().to_numpy()
    atr = atr_series(h, lo, c)
    out = []
    for i in range(1, len(c)):
        if np.isnan(k[i]) or np.isnan(k[i - 1]):
            continue
        if k[i - 1] >= 80 > k[i]:
            out.append((m15.end[i], -1, float(c[i] + atr[i]),
                        float(c[i])))
        elif k[i - 1] <= 20 < k[i]:
            out.append((m15.end[i], 1, float(c[i] - atr[i]),
                        float(c[i])))
    return _sound_setups(out)


def _plain_setups(m15: _F, name: str, build):
    """perf23b content cache for the plain M15 collectors
    (same seam as indicator_setups/candle_setups): these
    six were the only setup collectors recomputed on every
    scan although the M15 frame changes every 15 minutes
    and the earners scan on M5/M1 clocks.  _frame_sound
    gates first (a mutated df/array beside a warm entry
    refuses, never serves), the key is the exact frame
    content, callers get a copy, and an unhashable frame
    computes fresh."""
    if not _frame_sound(m15, "M15"):
        return []
    fk = _frame_key(m15.tf, m15.df)
    # Setup tuples carry m15.end[i] verbatim, tz spelling
    # included, so the end clock rides the key too.
    end_key = _end_content_key(m15.end)
    if fk is None or end_key is None:
        return build(m15)
    return list(_cached(("plain", fk, end_key, name),
                        lambda: build(m15)))


def fib_setups(m15: _F):
    return _plain_setups(m15, "fib", _fib_setups_uncached)


def bpr_setups(m15: _F):
    return _plain_setups(m15, "bpr", _bpr_setups_uncached)


def eqraid_setups(m15: _F):
    return _plain_setups(m15, "eqraid",
                         _eqraid_setups_uncached)


def ifvg_setups(m15: _F):
    return _plain_setups(m15, "ifvg", _ifvg_setups_uncached)


def divergence_setups(m15: _F):
    return _plain_setups(m15, "divergence",
                         _divergence_setups_uncached)


def stochrsi_setups(m15: _F):
    return _plain_setups(m15, "stochrsi",
                         _stochrsi_setups_uncached)


def sweep_reversal_setups(h1: _F):
    """Gate-passing sweep_reversal candidates (deadcensus:
    context, score, geometry floor, friction — hierarchy-lane
    registry gate)."""
    from ..execution.friction_gate import assess_entry_friction
    from ..execution.geometry_floor import assess_geometry
    from ..reader.reader import MarketReader
    from .sweep_reversal import SweepReversalPlaybook
    if not _frame_sound(h1, "H1"):
        return []
    df = h1.df.set_index(pd.DatetimeIndex(h1.df["time"]))
    pb = SweepReversalPlaybook()
    ctx = EngineContext(df=df, states=MarketReader().read(df),
                        years=1.0, instrument="XAUUSD")
    out = []
    for cand in pb.candidates(ctx):
        sig = cand.outcome.signal
        if _exact_dir(sig.direction) == 0 \
                or not isinstance(cand.entry_index, int) \
                or isinstance(cand.entry_index, bool) \
                or not 0 <= cand.entry_index < len(h1.c) \
                or not np.isfinite(cand.base_score):
            continue
        try:
            ok, _ = pb.check_context(cand, ctx)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            ok = False
        entry = sig.entry_ref or (
            sum(sig.entry_zone) / 2 if sig.entry_zone else 0)
        geo = assess_geometry(
            entry=entry, invalidation=sig.invalidation,
            targets=sig.targets, direction=sig.direction,
            atr=sig.atr)
        stop = _finite_pos(sig.broker_stop) \
            or _finite_pos(sig.invalidation)
        if _finite_pos(entry) is None or stop is None \
                or (entry - stop) * sig.direction <= 0:
            continue
        fric = assess_entry_friction(
            entry=entry, stop=stop, spread_price=0.24)
        if ok and cand.base_score >= pb.live_threshold \
                and not geo.refused \
                and not getattr(fric, "refused", False):
            i = cand.entry_index
            out.append((h1.end[i], int(sig.direction),
                        float(stop), float(h1.c[i])))
    return out


def _wma_series(x, n):
    """Weighted moving average, weights 1..n (perf15 stride
    dot; same math as rolling(n).apply(dot(v, w)/w.sum()) —
    NaN in a window poisons exactly that window)."""
    if type(n) is not int or not 1 <= n <= 100_000:
        return np.full(0, np.nan)
    arr = _float_array(x)
    if arr is None:
        try:
            size = len(x)
        except Exception:  # noqa: BLE001
            size = 0
        return np.full(size if type(size) is int
                       and 0 <= size <= 10_000_000 else 0,
                       np.nan)
    x = arr
    w = np.arange(1, n + 1, dtype=float)
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        out[n - 1:] = np.lib.stride_tricks \
            .sliding_window_view(x, n) @ w / w.sum()
        # pandas rolling reads an inf-bearing window as NaN,
        # not inf — match it exactly.
        inf_win = np.lib.stride_tricks.sliding_window_view(
            np.isinf(x), n).any(axis=1)
        out[n - 1:][inf_win] = np.nan
    return out


def _mean_deviation(x, n):
    """Rolling mean absolute deviation (perf15 stride form of
    rolling(n).apply(mean(abs(v - mean(v)))))."""
    if type(n) is not int or not 1 <= n <= 100_000:
        return np.full(0, np.nan)
    arr = _float_array(x)
    if arr is None:
        try:
            size = len(x)
        except Exception:  # noqa: BLE001
            size = 0
        return np.full(size if type(size) is int
                       and 0 <= size <= 10_000_000 else 0,
                       np.nan)
    x = arr
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        win = np.lib.stride_tricks.sliding_window_view(x, n)
        out[n - 1:] = np.mean(
            np.abs(win - win.mean(axis=1, keepdims=True)),
            axis=1)
    return out


def _indicator_setups_uncached(m15: _F, shape: str):
    """M15 indicator setups (indicators lane, exact measured
    definitions of scripts/indicator_variants.py).

    perf15: only the requested shape's indicator is computed.
    Every earner used to compute all ~23 indicators (0.11s on
    a live 3000-bar M15 frame) on every scan — the M1-close
    earners paid it every minute for a frame that changes
    every 15.  Formulas unchanged; a shape-irrelevant junk
    column (e.g. text tick_volume for keltner) no longer
    kills the earner."""

    if not _frame_sound(m15, "M15"):
        return []
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    if shape in ("rsi_cross", "rsi_50"):
        r = _rsi14(c)
    out = []
    def add(i, d, stop=None):
        stop = c[i] - d * atr[i] if stop is None else stop
        if not (np.isfinite(stop) and np.isfinite(c[i])
                and stop > 0 and c[i] > 0
                and (c[i] - stop) * d > 0):
            return
        out.append((m15.end[i], d,
                    float(stop), float(c[i])))
    if shape == "stoch_cross":
        hh = pd.Series(h).rolling(14).max()
        ll = pd.Series(lo).rolling(14).min()
        stoch = ((pd.Series(c) - ll)
                 / (hh - ll).replace(0, np.nan) * 100
                 ).rolling(3).mean().to_numpy()
    if shape in ("cci_cross", "vwap_reclaim"):
        tp = (h + lo + c) / 3
    if shape == "cci_cross":
        sma_tp = pd.Series(tp).rolling(20).mean()
        # perf15: stride-window mean deviation, same math as
        # rolling(20).apply(mean(abs(x-mean))) without the
        # per-window Python callback.
        md = pd.Series(_mean_deviation(tp, 20))
        cci = ((pd.Series(tp) - sma_tp)
               / (0.015 * md.replace(0, np.nan))).to_numpy()
    if shape in ("vwap_reclaim", "poc_reclaim", "obv_ema"):
        if "tick_volume" not in m15.df:
            vol = np.ones(len(c))
        else:
            raw_vol = m15.df["tick_volume"]
            # Junk volume is absent, never a crash and never
            # fabricated unit volume (round8): text crashed
            # the collector, negative/inf volume minted
            # VWAP/OBV setups from impossible flow.
            if pd.api.types.is_bool_dtype(raw_vol.dtype) \
                    or pd.api.types.is_complex_dtype(
                        raw_vol.dtype) \
                    or not pd.api.types.is_numeric_dtype(
                        raw_vol.dtype):
                return []
            vol = raw_vol.to_numpy(float)
            if vol.shape != c.shape \
                    or not np.isfinite(vol).all() \
                    or (vol < 0).any():
                return []
    if shape in ("vwap_reclaim", "pivot_reclaim"):
        day = pd.DatetimeIndex(m15.df["time"]).floor("D")
    if shape == "vwap_reclaim":
        vwap = (pd.Series(tp * vol).groupby(day).cumsum().to_numpy()
                / pd.Series(vol).groupby(day).cumsum().to_numpy())
    if shape in ("keltner_break", "adx_trend_pullback"):
        ema20 = pd.Series(c).ewm(span=20, adjust=False).mean().to_numpy()
    if shape in ("bb_squeeze_break", "bb_reversion"):
        bb_mid = pd.Series(c).rolling(20).mean()
        bb_sd = pd.Series(c).rolling(20).std()
        bb_up = (bb_mid + 2 * bb_sd).to_numpy()
        bb_lo = (bb_mid - 2 * bb_sd).to_numpy()
    if shape == "bb_squeeze_break":
        width = (bb_up - bb_lo) / np.maximum(bb_mid.to_numpy(), 1e-9)
        width_pct = pd.Series(width).rolling(100).rank(
            pct=True).to_numpy()
    if shape == "adx_trend_pullback":
        up_m = np.diff(h, prepend=h[0])
        dn_m = -np.diff(lo, prepend=lo[0])
        plus = np.where((up_m > dn_m) & (up_m > 0), up_m, 0.0)
        minus = np.where((dn_m > up_m) & (dn_m > 0), dn_m, 0.0)
        def wilder(x):
            return pd.Series(x).ewm(alpha=1 / 14,
                                    adjust=False).mean().to_numpy()
        pdi = 100 * wilder(plus) / np.maximum(atr, 1e-9)
        mdi = 100 * wilder(minus) / np.maximum(atr, 1e-9)
        dx = 100 * np.abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-9)
        adx = pd.Series(dx).ewm(alpha=1 / 14,
                                adjust=False).mean().to_numpy()
    if shape == "donchian_break":
        don_h = pd.Series(h).rolling(20).max().shift(1).to_numpy()
        don_l = pd.Series(lo).rolling(20).min().shift(1).to_numpy()
    # indicator-depth round 2 shapes (exact definitions of
    # scripts/indicator2_variants.py)
    def _ema(x, span):
        return pd.Series(x).ewm(span=span, adjust=False).mean().to_numpy()
    _wma = _wma_series
    if shape == "supertrend_flip":
        atr10 = atr_series(h, lo, c, period=10) \
            if "period" in atr_series.__code__.co_varnames else atr
    if shape in ("supertrend_flip", "ao_zero"):
        hl2 = (h + lo) / 2
    if shape == "supertrend_flip":
        up_band, lo_band = hl2 + 3 * atr10, hl2 - 3 * atr10
        st_dir = np.ones(len(c), dtype=int)
        fu, fl = up_band.copy(), lo_band.copy()
        for i in range(1, len(c)):
            fu[i] = up_band[i] if (up_band[i] < fu[i - 1]
                                   or c[i - 1] > fu[i - 1]) else fu[i - 1]
            fl[i] = lo_band[i] if (lo_band[i] > fl[i - 1]
                                   or c[i - 1] < fl[i - 1]) else fl[i - 1]
            st_dir[i] = 1 if c[i] > fu[i - 1] else (
                -1 if c[i] < fl[i - 1] else st_dir[i - 1])
    if shape == "ema_cross_9_21":
        ema9, ema21 = _ema(c, 9), _ema(c, 21)
    if shape == "williams_r":
        hh14 = pd.Series(h).rolling(14).max().to_numpy()
        ll14 = pd.Series(lo).rolling(14).min().to_numpy()
        willr = -100 * (hh14 - c) / np.maximum(hh14 - ll14, 1e-12)
    if shape == "aroon_cross":
        aroon_up = np.full(len(c), np.nan)
        aroon_dn = np.full(len(c), np.nan)
        if len(c) > 25:
            # perf18: sliding-window argmax/argmin — the
            # per-bar loop was 93ms on a 10k frame.  Same
            # windows, same first-index tie/NaN semantics;
            # 100*k/25 is exact in float.
            _win = np.lib.stride_tricks.sliding_window_view
            aroon_up[25:] = 100 * np.argmax(
                _win(h, 26), axis=1) / 25
            aroon_dn[25:] = 100 * np.argmin(
                _win(lo, 26), axis=1) / 25
    if shape == "sar_flip":
        sar = np.full(len(c), np.nan)
        sar_dir = np.ones(len(c), dtype=int)
        if len(c) > 2:
            sar[1] = lo[0]
            ep, af = h[1], 0.02
            for i in range(2, len(c)):
                prev = sar[i - 1] + af * (ep - sar[i - 1])
                if sar_dir[i - 1] > 0:
                    prev = min(prev, lo[i - 1], lo[i - 2])
                    if lo[i] < prev:
                        sar_dir[i], sar[i], ep, af = -1, ep, lo[i], 0.02
                    else:
                        sar_dir[i], sar[i] = 1, prev
                        if h[i] > ep:
                            ep, af = h[i], min(af + 0.02, 0.2)
                else:
                    prev = max(prev, h[i - 1], h[i - 2])
                    if h[i] > prev:
                        sar_dir[i], sar[i], ep, af = 1, ep, h[i], 0.02
                    else:
                        sar_dir[i], sar[i] = -1, prev
                        if lo[i] < ep:
                            ep, af = lo[i], min(af + 0.02, 0.2)
    if shape == "hull_slope":
        hma = _wma(2 * _wma(c, 10) - _wma(c, 20), 4)
    if shape == "roc_zero":
        roc = np.full(len(c), np.nan)
        roc[14:] = (c[14:] / np.maximum(c[:-14], 1e-12) - 1) * 100
    if shape in ("tsi_cross", "obv_ema"):
        mom = np.diff(c, prepend=c[0])
    if shape == "tsi_cross":
        tsi = 100 * _ema(_ema(mom, 25), 13) / np.maximum(
            _ema(_ema(np.abs(mom), 25), 13), 1e-12)
        tsi_sig = _ema(tsi, 7)
    if shape == "ao_zero":
        ao = (pd.Series(hl2).rolling(5).mean()
              - pd.Series(hl2).rolling(34).mean()).to_numpy()
    if shape == "macd_hist_flip":
        macd_line = _ema(c, 12) - _ema(c, 26)
        macd_hist = macd_line - _ema(macd_line, 9)
    if shape == "bb_reversion":
        pctb = ((pd.Series(c) - (bb_mid - 2 * bb_sd))
                / np.maximum(4 * bb_sd, 1e-12)).to_numpy()
    if shape == "pivot_reclaim":
        dfd = pd.DataFrame({"day": day, "h": h, "lo": lo, "c": c})
        daily = dfd.groupby("day").agg(hh=("h", "max"), ll=("lo", "min"),
                                       cc=("c", "last"))
        pivot = day.map(((daily.hh + daily.ll + daily.cc) / 3)
                        .shift(1)).to_numpy(float)
    if shape == "obv_ema":
        obv = np.cumsum(np.sign(mom) * vol)
        obv_ema = _ema(obv, 20)
    poc = np.full(len(c), np.nan)
    if shape == "poc_reclaim":
        for i in range(200, len(c)):
            seg_c, seg_v = c[i - 200:i], vol[i - 200:i]
            # A corrupt segment (non-finite close/volume,
            # negative volume, flat range, no volume) has
            # no POC — argmax over NaN/negative weights
            # would fabricate one.
            if not (np.isfinite(seg_c).all()
                    and np.isfinite(seg_v).all()) \
                    or (seg_v < 0).any() \
                    or float(seg_v.sum()) <= 0 \
                    or float(seg_c.max()) <= float(seg_c.min()):
                continue
            bins = np.linspace(seg_c.min(), seg_c.max(), 51)
            idx = np.clip(np.digitize(seg_c, bins) - 1, 0, 49)
            w = np.bincount(idx, weights=seg_v, minlength=50)
            if not np.isfinite(w).all():
                continue
            poc[i] = (bins[w.argmax()]
                      + bins[w.argmax() + 1]) / 2
    for i in range(210, len(c)):
        if shape == "rsi_cross":
            if r[i - 1] >= 70 > r[i]: add(i, -1)
            if r[i - 1] <= 30 < r[i]: add(i, 1)
        elif shape == "rsi_50":
            if r[i - 1] <= 50 < r[i]: add(i, 1)
            if r[i - 1] >= 50 > r[i]: add(i, -1)
        elif shape == "stoch_cross" and not np.isnan(stoch[i]):
            if stoch[i - 1] >= 80 > stoch[i]: add(i, -1)
            if stoch[i - 1] <= 20 < stoch[i]: add(i, 1)
        elif shape == "cci_cross" and not np.isnan(cci[i]):
            if cci[i - 1] >= 100 > cci[i]: add(i, -1)
            if cci[i - 1] <= -100 < cci[i]: add(i, 1)
        elif shape == "vwap_reclaim":
            if c[i - 1] <= vwap[i - 1] and c[i] > vwap[i]:
                add(i, 1, vwap[i] - 0.5 * atr[i])
            if c[i - 1] >= vwap[i - 1] and c[i] < vwap[i]:
                add(i, -1, vwap[i] + 0.5 * atr[i])
        elif shape == "poc_reclaim" and np.isfinite(poc[i]) \
                and np.isfinite(poc[i - 1]) \
                and np.isfinite(atr[i]):
            if c[i - 1] <= poc[i - 1] and c[i] > poc[i]:
                add(i, 1, poc[i] - 0.5 * atr[i])
            if c[i - 1] >= poc[i - 1] and c[i] < poc[i]:
                add(i, -1, poc[i] + 0.5 * atr[i])
        elif shape == "keltner_break":
            if c[i] > ema20[i] + 2 * atr[i] and \
                    c[i - 1] <= ema20[i - 1] + 2 * atr[i - 1]:
                add(i, 1, ema20[i])
            if c[i] < ema20[i] - 2 * atr[i] and \
                    c[i - 1] >= ema20[i - 1] - 2 * atr[i - 1]:
                add(i, -1, ema20[i])
        elif shape == "bb_squeeze_break" and width_pct[i - 1] < 0.2:
            if c[i] > bb_up[i]: add(i, 1, float(bb_mid.iloc[i]))
            if c[i] < bb_lo[i]: add(i, -1, float(bb_mid.iloc[i]))
        elif shape == "donchian_break":
            if c[i] > don_h[i] and c[i - 1] <= don_h[i - 1]:
                add(i, 1, don_l[i])
            if c[i] < don_l[i] and c[i - 1] >= don_l[i - 1]:
                add(i, -1, don_h[i])
        elif shape == "adx_trend_pullback" and adx[i] > 25:
            if pdi[i] > mdi[i] and c[i - 1] <= ema20[i - 1] \
                    and c[i] > ema20[i]:
                add(i, 1, ema20[i] - atr[i])
            if mdi[i] > pdi[i] and c[i - 1] >= ema20[i - 1] \
                    and c[i] < ema20[i]:
                add(i, -1, ema20[i] + atr[i])
        elif shape == "supertrend_flip":
            if st_dir[i] != st_dir[i - 1]:
                add(i, int(st_dir[i]),
                    fl[i] if st_dir[i] > 0 else fu[i])
        elif shape == "ema_cross_9_21":
            if ema9[i - 1] <= ema21[i - 1] and ema9[i] > ema21[i]:
                add(i, 1, ema21[i] - atr[i])
            if ema9[i - 1] >= ema21[i - 1] and ema9[i] < ema21[i]:
                add(i, -1, ema21[i] + atr[i])
        elif shape == "williams_r" and not np.isnan(willr[i]):
            if willr[i - 1] >= -20 > willr[i]:
                add(i, -1)
            if willr[i - 1] <= -80 < willr[i]:
                add(i, 1)
        elif shape == "aroon_cross" and not np.isnan(aroon_up[i]):
            if aroon_up[i - 1] <= aroon_dn[i - 1] \
                    and aroon_up[i] > aroon_dn[i] and aroon_up[i] > 50:
                add(i, 1)
            if aroon_dn[i - 1] <= aroon_up[i - 1] \
                    and aroon_dn[i] > aroon_up[i] and aroon_dn[i] > 50:
                add(i, -1)
        elif shape == "sar_flip":
            if sar_dir[i] != sar_dir[i - 1] and not np.isnan(sar[i]):
                add(i, int(sar_dir[i]), sar[i])
        elif shape == "hull_slope" and not np.isnan(hma[i]) \
                and not np.isnan(hma[i - 2]):
            s_now, s_prev = hma[i] - hma[i - 1], hma[i - 1] - hma[i - 2]
            if s_prev <= 0 < s_now:
                add(i, 1, hma[i] - atr[i])
            if s_prev >= 0 > s_now:
                add(i, -1, hma[i] + atr[i])
        elif shape == "roc_zero" and not np.isnan(roc[i]):
            if roc[i - 1] <= 0 < roc[i]:
                add(i, 1)
            if roc[i - 1] >= 0 > roc[i]:
                add(i, -1)
        elif shape == "tsi_cross":
            if tsi[i - 1] <= tsi_sig[i - 1] and tsi[i] > tsi_sig[i]:
                add(i, 1)
            if tsi[i - 1] >= tsi_sig[i - 1] and tsi[i] < tsi_sig[i]:
                add(i, -1)
        elif shape == "ao_zero" and not np.isnan(ao[i]):
            if ao[i - 1] <= 0 < ao[i]:
                add(i, 1)
            if ao[i - 1] >= 0 > ao[i]:
                add(i, -1)
        elif shape == "macd_hist_flip":
            if macd_hist[i - 1] <= 0 < macd_hist[i]:
                add(i, 1)
            if macd_hist[i - 1] >= 0 > macd_hist[i]:
                add(i, -1)
        elif shape == "bb_reversion" and not np.isnan(pctb[i]):
            if pctb[i - 1] >= 1 > pctb[i]:
                add(i, -1)
            if pctb[i - 1] <= 0 < pctb[i]:
                add(i, 1)
        elif shape == "pivot_reclaim" and not np.isnan(pivot[i]):
            if c[i - 1] <= pivot[i] and c[i] > pivot[i]:
                add(i, 1, pivot[i] - 0.5 * atr[i])
            if c[i - 1] >= pivot[i] and c[i] < pivot[i]:
                add(i, -1, pivot[i] + 0.5 * atr[i])
        elif shape == "obv_ema":
            if obv[i - 1] <= obv_ema[i - 1] and obv[i] > obv_ema[i]:
                add(i, 1)
            if obv[i - 1] >= obv_ema[i - 1] and obv[i] < obv_ema[i]:
                add(i, -1)
    return out


def indicator_setups(m15: _F, shape: str):
    """Cached by exact frame content (perf15): the M15 setup
    frame is unchanged across 14 of 15 M1 closes and across
    every M5-clock earner sharing the shape, so the collector
    runs once per M15 close, not once per scan.  tick_volume
    rides the key when present (vwap/poc/obv read it); an
    unhashable frame computes fresh, never a shared fallback.
    Callers get a copy — mutating the returned list cannot
    poison the cache."""
    if not _frame_sound(m15, "M15") or type(shape) is not str:
        return []
    fk = _frame_key(m15.tf, m15.df)
    if fk is None:
        return _indicator_setups_uncached(m15, shape)
    hit = _cached(("ind", fk, shape),
                  lambda: _indicator_setups_uncached(m15, shape))
    return list(hit)


def _candle_setups_uncached(f: _F, pattern: str,
                            ha_candles: bool = False):
    """Candlestick-pattern setups (candle-hier lane 2026-12-12,
    predeclared in scripts/candle_hier_variants.py): taxonomy
    pattern completing on the setup frame, direction from the
    taxonomy (indecision names never produced), stop beyond the
    3-bar pattern extreme -/+ 0.1 ATR.  ``ha_candles`` runs the
    same taxonomy on Heikin Ashi OHLC of the setup frame; stop
    still from real bars (the level that invalidates)."""
    if not _frame_sound(f) or not isinstance(ha_candles, bool):
        return []
    from ..live.candle_taxonomy import patterns_at
    atr = atr_series(f.h, f.lo, f.c)
    if ha_candles:
        o, h, lo, c = f.ha
    else:
        o, h, lo, c = f.o, f.h, f.lo, f.c

    def _scan():
        return [(i, name, d)
                for i in range(210, len(f.c))
                for name, d in patterns_at(
                    o, h, lo, c, float(atr[i]), i)]

    # perf17b: the taxonomy scan reads only the _F snapshot
    # arrays, so the prep content key identifies it exactly;
    # re-hashing f.df per scan bought nothing.  A hand-built
    # _F (no prep key) hashes as before.
    _fk = getattr(f, "_key", None) or _frame_key(f.tf, f.df)
    hits = _cached(("candle", _fk, bool(ha_candles))
                   if _fk is not None else None, _scan)
    out = []
    for i, name, d in hits:
        if name != pattern or d == 0:
            continue
        if d > 0:
            stop = float(f.lo[max(0, i - 2):i + 1].min()
                         - 0.1 * atr[i])
        else:
            stop = float(f.h[max(0, i - 2):i + 1].max()
                         + 0.1 * atr[i])
        if not (np.isfinite(stop) and np.isfinite(f.c[i])
                and stop > 0 and f.c[i] > 0):
            continue  # corrupt ATR/extreme: no candidate, never
            # a NaN stop into geometry/risk
        out.append((f.end[i], int(d), stop, float(f.c[i])))
    return out


def candle_setups(f: _F, pattern: str, ha_candles: bool = False):
    """Cached by exact frame content (perf15, same seam as
    indicator_setups): taxonomy scan + ATR + stop derivation
    run once per setup-frame close, not once per scan clock.
    Copy out, unhashable computes fresh."""
    if not _frame_sound(f) or not isinstance(ha_candles, bool) \
            or type(pattern) is not str:
        return []
    fk = _frame_key(f.tf, f.df)
    if fk is None:
        return _candle_setups_uncached(f, pattern, ha_candles)
    return list(_cached(
        ("candle_setups", fk, pattern, bool(ha_candles)),
        lambda: _candle_setups_uncached(f, pattern, ha_candles)))


def _end_content_key(end):
    """Content hash of a base frame's bar-end array, or None
    (compute fresh).  The setup tuples read f.end[i] verbatim,
    tz spelling included, so the key names the dtype/tz as
    well as the instants; junk or mixed-tz ends are unhashable
    here and simply never cache."""
    try:
        if type(end) is pd.DatetimeIndex:
            return (str(end.dtype), hashlib.blake2b(
                end.asi8.tobytes(), digest_size=16).hexdigest())
        if type(end) is np.ndarray and end.ndim == 1:
            if end.dtype.kind == "M":
                return (str(end.dtype), hashlib.blake2b(
                    end.tobytes(), digest_size=16).hexdigest())
            if end.dtype == object and len(end) \
                    and type(end[0]) is pd.Timestamp:
                tz = end[0].tzinfo
                if all(type(x) is pd.Timestamp
                       and x.tzinfo is tz for x in end):
                    return (f"object:{tz}", hashlib.blake2b(
                        pd.DatetimeIndex(end).asi8.tobytes(),
                        digest_size=16).hexdigest())
        return None
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unhashable: no cache
        return None


def _registry_cache_key(pb, fr):
    """Exact content key for _registry_setups (perf19b), or
    None to compute fresh.  Recomputed on every call, so an
    in-place mutation of any input misses: full df hash of
    every frame the uncached scan actually reads (aux
    columns included — the reader and sweep read volume),
    plus the base frame's c/end arrays the output tuples read
    directly (no _frame_sound gate guards this path, so a
    forged array must miss).  The QM hierarchy trio shares
    base_cls/base_tf/base_route/spread, so one scan serves
    all three trigger approaches.

    perf23b: the key used to name EVERY threaded frame, so
    an M5 close re-ran the H1 sweep/inversion base scans
    whole although those base playbooks have no set_frames
    and read only their base frame.  The read set is now
    exactly the uncached path's: the base frame, plus —
    only when the base instance actually has set_frames —
    the frames its signature threads and the M5/H1/H4
    positional fallback frames.  Presence is keyed too:
    a read frame appearing/disappearing changes the call."""
    try:
        base_cls = pb.base_cls
        if not isinstance(base_cls, type) \
                or type(pb.base_tf) is not str \
                or pb.base_tf not in TF_MIN \
                or type(pb.base_route) is not str \
                or type(fr) is not dict \
                or pb.base_tf not in fr:
            return None
        spread = pb.spread
        threshold = base_cls.live_threshold
        if type(spread) not in (int, float) \
                or type(threshold) not in (int, float) \
                or not math.isfinite(spread) \
                or not math.isfinite(threshold):
            return None
        # perf23b read set (see docstring): instantiate the
        # base exactly as the uncached path does to learn
        # whether/how it threads frames; a base that cannot
        # instantiate computes fresh (the uncached path
        # raises there as before).
        import inspect

        base_pb = base_cls()
        read_tfs = {pb.base_tf}
        setter = getattr(base_pb, "set_frames", None)
        if setter is not None:
            params = inspect.signature(setter).parameters
            read_tfs |= {tf for tf in TF_MIN
                         if tf.lower() + "_df" in params}
            read_tfs |= {"M5", "H1", "H4"}  # TypeError fallback
        parts = []
        for tf in TF_MIN:
            if tf not in read_tfs:
                continue
            if tf not in fr:
                parts.append((tf, None))
                continue
            fk = frame_content_key(fr[tf].df)
            if fk is None:
                return None
            parts.append((tf, fk))
        base_f = fr[pb.base_tf]
        c_key = arrays_content_key(base_f.c)
        end_key = _end_content_key(base_f.end)
        if c_key is None or end_key is None:
            return None
        return (base_cls, pb.base_tf, pb.base_route,
                float(spread), float(threshold),
                tuple(parts), c_key, end_key)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unhashable: fresh
        return None


class _HierarchyBase(Playbook):
    live = True
    live_threshold = 0.0
    session_scope = "any"
    hunting_ground = HuntingGround()
    regime_scope = "both"
    target_r = 1.5
    measured = ""
    shape = ""
    base_cls = None
    base_tf = ""
    base_route = ""
    bias_kind = "ema"       # ema | ha | ema_counter
    # m1_bos | m5_bos | ha_m5 | setup_close | m1_bos_close
    # (M1 native scan, entry at the BOS bar close) |
    # m1_bos_retest (resting limit at the broken swing level)
    trigger_kind = "m1_bos"
    _scan_tf: ClassVar[str] = "M5"
    # live scan windows (tail); measurement subclasses widen
    # Immutable: in-place mutation rewired every hierarchy
    # earner's warmup window at once (round8); measurement
    # subclasses widen by declaring their own mapping.
    _scan_tail: ClassVar = MappingProxyType(
        {"M1": 30000, "M15": 4000, "H1": 4000})

    def __init__(self, *, spread: float = 0.24) -> None:
        self.spread = sound_spread(spread)
        self._fr = {}
        # Entry-approach evidence exists from construction:
        # a refused/short scan must read zeroed stats, never
        # AttributeError (battery51).
        self._entry_stats = {"triggered": 0, "filled": 0}

    def set_frames(self, m5_df=None, h1_df=None, h4_df=None,
                   d1_df=None, m15_df=None, m1_df=None) -> None:
        for tf, df in (("M5", m5_df), ("H1", h1_df), ("H4", h4_df),
                       ("D1", d1_df), ("M15", m15_df),
                       ("M1", m1_df)):
            self._fr[tf] = _norm(df)

    # -- setup collectors: (close_time, dir, stop, price) --------
    def _setups(self, fr):
        if self.shape == "macd":
            m1 = fr["M1"]
            df = m1.df.set_index(pd.DatetimeIndex(m1.df["time"]))
            ctx = EngineContext(df=df, states=[], years=1.0,
                                instrument="XAUUSD")
            return [(m1.end[cand.entry_index],
                     int(cand.outcome.signal.direction),
                     float(cand.outcome.signal.invalidation),
                     float(m1.c[cand.entry_index]))
                    for cand in MacdMomentumPlaybook().candidates(ctx)]
        if self.shape == "cisd":
            m15 = fr["M15"]
            return [(m15.end[t.index], int(t.direction),
                     float(t.stop), float(m15.c[t.index]))
                    for t in gen_triggers(m15.df)
                    if t.kind == "cisd"]
        if self.shape == "cloud":
            m15 = fr["M15"]
            ich = ichimoku_trades(m15.df, fr["H1"].df, fr["H4"].df)
            return [(m15.end[i], int(d), float(stop),
                     float(m15.c[i]))
                    for (i, d, stop, _n)
                    in ich.get("cloud_break_nobias", [])]
        if self.shape == "fib":
            return fib_setups(fr["M15"])
        if self.shape == "ifvg":
            return ifvg_setups(fr["M15"])
        if self.shape == "bpr":
            return bpr_setups(fr["M15"])
        if self.shape == "eqraid":
            return eqraid_setups(fr["M15"])
        if self.shape == "divergence":
            return divergence_setups(fr["M15"])
        if self.shape == "stochrsi":
            return stochrsi_setups(fr["M15"])
        if self.shape.startswith("ind:"):
            return indicator_setups(fr["M15"], self.shape[4:])
        if self.shape.startswith(("candle:", "candleha:")):
            ha = self.shape.startswith("candleha:")
            _k, tf, pattern = self.shape.split(":", 2)
            return candle_setups(fr[tf], pattern, ha_candles=ha)
        if self.base_cls is not None:
            return self._registry_setups(fr)
        return []

    def _registry_setups(self, fr):
        # perf19b content-key cache: the QM trio ran the same
        # full 10k-bar base scan three times per M5 close
        # (~99s synthetic), sweep/inversion re-ran the H1
        # reader scan on 11 of 12 closes.  Key recomputed
        # every call (mutation misses), copy-out (the stored
        # list is never the returned list; tuples immutable),
        # unhashable computes fresh.  QM windowing is NOT
        # byte-identical (ATR seed / aged-out touches) and is
        # not done here.
        key = _registry_cache_key(self, fr)
        if key is None:
            return self._registry_setups_uncached(fr)
        return list(_cached(
            ("registry", key),
            lambda: list(self._registry_setups_uncached(fr))))

    def _registry_setups_uncached(self, fr):
        """Hierarchy2 earners: the base playbook's own candidates
        on its native frame, measured gates (score, geometry,
        friction; H1-roster context), exact pipeline of
        scripts/hierarchy2_variants.py."""
        import inspect

        from ..execution.friction_gate import assess_entry_friction
        from ..execution.geometry_floor import assess_geometry
        from ..reader.reader import MarketReader
        f = fr[self.base_tf]
        df = f.df.set_index(pd.DatetimeIndex(f.df["time"]))
        states = MarketReader().read(df) \
            if self.base_tf in ("H1", "H4", "D1") else []
        pb = self.base_cls()
        if hasattr(pb, "set_frames"):
            kw = {tf.lower() + "_df": fr[tf].df
                  for tf in fr if tf in TF_MIN}
            params = inspect.signature(pb.set_frames).parameters
            try:
                pb.set_frames(**{k: v for k, v in kw.items()
                                 if k in params})
            except TypeError:
                pb.set_frames(fr["M5"].df, fr.get("H1").df
                              if fr.get("H1") else None,
                              fr.get("H4").df
                              if fr.get("H4") else None)
        ctx = EngineContext(df=df, states=states, years=1.0,
                            instrument="XAUUSD")
        out = []
        try:
            # Callback rebinding (play15c): inner producer
            # rebinding judges/vocab mid-scan must not
            # change the gates or poison the next scan.
            import sys
            with _pinned_machinery(
                    sys.modules[__name__],
                    sys.modules[
                        "goldenswing.playbooks.signal_sanity"]):
                inner = list(pb.candidates(ctx) or [])[:100000]
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk producer
            return []
        for cand in inner:
            # One snapshot (round14): a flipping inner
            # direction answered long to the geometry
            # reads and short to the setup row.
            snap = snapshot_signal(
                getattr(getattr(cand, "outcome", None),
                        "signal", None))
            if snap is None:
                continue
            direction = _exact_dir(snap["direction"])
            invalidation = _finite_pos(snap["invalidation"])
            try:
                base_score = float(cand.base_score) \
                    if type(cand.base_score) in _EXACT_NUMBERS \
                    else None
            except (OverflowError, ValueError):
                base_score = None
            if direction == 0 \
                    or invalidation is None \
                    or type(cand.entry_index) is not int \
                    or not 0 <= cand.entry_index < len(f.c) \
                    or base_score is None \
                    or not math.isfinite(base_score) \
                    or base_score < pb.live_threshold:
                continue
            if self.base_route == "h1_roster":
                try:
                    ok, _ = pb.check_context(cand, ctx)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    ok = False
                if not ok:
                    continue
            entry = snap["entry_ref"] or (
                sum(snap["entry_zone"]) / 2
                if snap["entry_zone"] else 0)
            stop = _finite_pos(snap["broker_stop"]) \
                or invalidation
            if _finite_pos(entry) is None or stop is None \
                    or (entry - stop) * direction <= 0:
                continue
            geo = assess_geometry(
                entry=entry, invalidation=invalidation,
                targets=snap["targets"], direction=direction,
                atr=snap["atr"])
            fric = assess_entry_friction(
                entry=entry, stop=stop, spread_price=self.spread)
            if geo.refused or getattr(fric, "refused", False):
                continue
            i = cand.entry_index
            out.append((f.end[i], direction, stop,
                        float(f.c[i])))
        return out

    def _bias_ok(self, fr, t, d):
        """HTF bias from the last CLOSED bar, fresh and finite.
        A NaN close/EMA used to pass the EMA read (NaN <= 0 is
        False) and an ancient bar from a dead feed voted
        forever; both refuse now (play5b audit)."""
        d = _exact_dir(d)
        if d == 0 or t is None:
            return False
        if type(t) is pd.Timestamp:
            if t.value == np.iinfo(np.int64).min:
                return False  # NaT
        elif pd.isna(t):
            return False
        if self.bias_kind not in ("ema", "ha", "ema_counter",
                                  "h4_ema"):
            return False

        stamp = _stamp_ns(t)

        def _closed(f):
            end_ns = getattr(f, "end_ns", None)
            if stamp is not None and end_ns is not None \
                    and stamp[1] == f.end_aware:
                return int(np.searchsorted(
                    end_ns, stamp[0], side="right")) - 1
            return f.closed_idx(t)

        def fresh(tf, f, i):
            if i < 200:
                return False
            # perf17b: int64 clock when both sides carry one
            # (identical ordering/freshness); object-clock
            # fallback for anything else, mixed awareness
            # included — it raises/refuses as before.
            end_ns = getattr(f, "end_ns", None)
            if stamp is not None and end_ns is not None \
                    and stamp[1] == f.end_aware:
                return 0 <= stamp[0] - int(end_ns[i]) <= \
                    TF_MIN[tf] * 60_000_000_000 + 96 * 3_600_000_000_000
            return np.timedelta64(0, "ns") <= (t - f.end[i]) \
                <= np.timedelta64(TF_MIN[tf], "m") + _STALE_EXTRA

        if self.bias_kind == "ha":
            f = fr.get("H4")
            if f is None:
                return False
            i = _closed(f)
            if not fresh("H4", f, i):
                return False
            ha_o, _h, _l, ha_c = f.ha
            return bool(np.isfinite(ha_c[i])
                        and np.isfinite(ha_o[i])
                        and np.isfinite(f.ema200[i])
                        and (ha_c[i] - ha_o[i]) * d > 0
                        and (ha_c[i] - f.ema200[i]) * d > 0)
        want = -d if self.bias_kind == "ema_counter" else d
        # h4_ema: H4-only EMA200 bias (Paul setups lane: the
        # "+H4" context shapes declare H4, not D1+H4)
        tfs = ("H4",) if self.bias_kind == "h4_ema" \
            else ("D1", "H4")
        for tf in tfs:
            f = fr.get(tf)
            if f is None:
                return False
            i = _closed(f)
            if not fresh(tf, f, i) \
                    or not np.isfinite(f.c[i]) \
                    or not np.isfinite(f.ema200[i]) \
                    or (f.c[i] - f.ema200[i]) * want <= 0:
                return False
        return True

    def _identity_ok(self) -> bool:
        # Instance-shadowed identity trades a different measured
        # shape under the registered name (play7b).  Class-level
        # measurement variants stay available; a mutated instance
        # is not one.  _scan_tail junk (0/negative/bool) silently
        # re-windowed warmup the same way.
        for attr in ("name", "shape", "bias_kind", "trigger_kind",
                     "target_r", "base_cls", "base_tf", "base_route",
                     "paul_shape", "measured", "_scan_tail"):
            if attr in self.__dict__:
                mine = self.__dict__[attr]
                theirs = getattr(type(self), attr, None)
                # Exact identity: a str subclass stored as
                # "fib" whose __eq__ answers for the class
                # shape trades one shape, journals another.
                if type(mine) is not type(theirs) \
                        or mine != theirs:
                    return False
        # Class-level mutation after creation (target_r /
        # shape / trigger_kind rewritten on the registered
        # class) is the same different shape (census8a);
        # measurement variants declare a subclass.
        if not _pin_ok_class(type(self)):
            return False
        for attr in ("name", "shape", "bias_kind", "trigger_kind",
                     "base_tf", "base_route", "measured"):
            if type(getattr(self, attr, "")) is not str:
                return False
        spread = getattr(self, "spread", None)
        if type(spread) not in _EXACT_NUMBERS:
            return False
        try:
            spread_f = float(spread)
        except (OverflowError, ValueError):
            return False
        if not math.isfinite(spread_f) \
                or not 0 <= spread_f <= 100:
            return False
        tail = self._scan_tail
        return bool(type(tail) in (dict, MappingProxyType)
                    and all(
                        type(k) is str and k in TF_MIN
                        and type(v) is int
                        and 1 <= v <= 1_000_000
                        for k, v in tail.items()))

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        # Entry-approach lane: m1_bos_close scans on the M1
        # clock (native_tf M1, dispatched on every M1 close)
        # and enters at the BOS bar's own close; every other
        # trigger kind scans M5 as before.
        # Lying/respelled vocabulary fails closed: an unknown
        # trigger_kind used to fall through to the M1-BOS
        # branch and trade a different measured shape (play6b).
        # Stats zero at scan entry, before any refusal below,
        # so a refused scan reads 0/0, never stale counts.
        self._entry_stats = {"triggered": 0, "filled": 0}
        shape_ok = bool(getattr(self, "paul_shape", "")) \
            or self.base_cls is not None \
            or (type(self.shape) is str
                and self.shape in _SHAPES) \
            or (type(self.shape) is str
                and (self.shape.startswith("ind:")
                     or (self.shape.startswith(
                         ("candle:", "candleha:"))
                         and self.shape.split(":")[1] in TF_MIN)))
        if not self._identity_ok() \
                or type(self.trigger_kind) is not str \
                or self.trigger_kind not in _TRIGGER_KINDS \
                or type(self.bias_kind) is not str \
                or self.bias_kind not in _BIAS_KINDS \
                or not shape_ok \
                or _finite_pos(self.target_r) is None:
            self.last_error = "unknown hierarchy vocabulary"
            return []
        instrument = getattr(ctx, "instrument", None) \
            if ctx is not None else None
        if type(instrument) is not str \
                or instrument not in ("XAUUSD", "GC=F"):
            # Generation, not only check_live_signal (round9):
            # hierarchy minted gold candidates on EURUSD.
            self.last_error = (
                "validated instrument is gold, got "
                f"{safe_echo(instrument)}")
            return []
        scan_tf = "M1" if self.trigger_kind == "m1_bos_close" \
            else "M5"
        scandf = _norm(ctx.df)
        if scandf is None or len(scandf) < 320:
            return []
        need = {"M5": scandf if scan_tf == "M5"
                else self._fr.get("M5"),
                "H1": self._fr.get("H1"),
                "H4": self._fr.get("H4"), "D1": self._fr.get("D1"),
                "M15": self._fr.get("M15"),
                "M1": scandf if scan_tf == "M1"
                else self._fr.get("M1")}
        if need["M5"] is None:
            return []  # M5 ATR/geometry basis, never guessed
        if (self.shape in ("cisd", "cloud", "fib", "ifvg", "bpr",
                           "eqraid", "divergence", "stochrsi")
                or self.shape.startswith("ind:")) \
                and need["M15"] is None:
            return []
        if self.base_cls is not None and need.get(
                self.base_tf) is None:
            return []
        if self.shape.startswith(("candle:", "candleha:")) \
                and need.get(self.shape.split(":")[1]) is None:
            return []
        if self.shape == "macd" and need["M1"] is None:
            return []
        if self.shape == "cloud" and need["H1"] is None:
            return []
        if self.trigger_kind in ("m1_bos", "m1_bos_close",
                                 "m1_bos_retest") \
                and need["M1"] is None:
            return []
        if need["H4"] is None or need["D1"] is None:
            return []
        # Frame-meta dissent + foreign-scale threaded
        # frames (round14): a silver HTF/trigger frame
        # voted bias/BOS beside a gold scan, and attrs
        # naming EURUSD/another clock rode through.
        anchor = float(scandf["close"].iloc[-1])
        scan_end = pd.DatetimeIndex(scandf["time"])[-1]
        for tf, df in need.items():
            if df is None:
                continue
            # As-of the scan end (a threaded frame may
            # run past a historical scan segment; its
            # later closes are not this scan's scale).
            times = pd.DatetimeIndex(df["time"])
            at = int(times.searchsorted(scan_end,
                                         side="right")) - 1
            if at < 0 or not frame_meta_ok(df, tf) \
                    or not scale_coherent(
                        anchor,
                        [float(df["close"].iloc[at])]):
                self.last_error = (
                    f"foreign-scale/meta frame: {tf}")
                return []
        # Mixed naive/aware clocks cannot be ordered against
        # each other honestly: refuse, never guess an offset.
        aware = {getattr(df["time"].dtype, "tz", None) is not None
                 for df in need.values() if df is not None}
        if len(aware) > 1:
            self.last_error = "mixed naive/aware frame clocks"
            return []
        if aware == {False}:
            # A naive clock crashed the scan (datetime64 end
            # searchsorted against a Timestamp raises TypeError,
            # which the wrapper re-raises as a caller error) —
            # fail closed with evidence instead (round9).  The
            # measured/live clocks are tz-aware; naive was
            # never a minting shape.
            self.last_error = "naive frame clocks: hierarchy " \
                "measured on tz-aware clocks"
            return []
        # live scan windows (tail), warmup preserved by size
        tail = self._scan_tail
        fr = {}
        for tf, df in need.items():
            if df is None:
                continue
            if tf in tail and tf != scan_tf and len(df) > tail[tf]:
                df = df.iloc[-tail[tf]:].reset_index(drop=True)
            fr[tf] = _prep_frame(tf, df)
        m5 = fr["M5"]
        # perf17b: frames were just prepped above, so their
        # content keys ride into the BOS caches (no re-hash,
        # no mutation window), and BOS event times read off
        # the int64 clock when the frame carries one.
        bos1 = _prep_bos(fr["M1"], fk=fr["M1"]._key) \
            if "M1" in fr else []
        bos1_t_ns = fr["M1"].end_ns[[i for i, _ in bos1]] \
            if "M1" in fr and fr["M1"].end_ns is not None \
            else None
        bos1_t = np.array([fr["M1"].end[i] for i, _ in bos1]) \
            if bos1 and bos1_t_ns is None \
            else np.array([], dtype="datetime64[ns]")
        bos5 = _prep_bos(m5, fk=m5._key) \
            if self.trigger_kind == "m5_bos" else []
        bos5_t_ns = m5.end_ns[[i for i, _ in bos5]] \
            if m5.end_ns is not None else None
        bos5_t = np.array([m5.end[i] for i, _ in bos5]) \
            if bos5 and bos5_t_ns is None \
            else np.array([], dtype="datetime64[ns]")
        bos1_lv = _prep_bos_levels(fr["M1"], fk=fr["M1"]._key) \
            if self.trigger_kind == "m1_bos_retest" \
            and "M1" in fr else []
        ha_o, ha_h, ha_l, ha_c = m5.ha

        def _ss(f, value, side):
            """searchsorted(f.end, value) on the int64 clock
            when both sides carry one; object clock else."""
            stamp = _stamp_ns(value)
            end_ns = getattr(f, "end_ns", None)
            if stamp is not None and end_ns is not None \
                    and stamp[1] == f.end_aware:
                return int(np.searchsorted(
                    end_ns, stamp[0], side=side))
            return int(np.searchsorted(f.end, value, side=side))

        def _late(f, i, value, limit_ns, limit_td):
            """f.end[i] - value > limit, either clock."""
            stamp = _stamp_ns(value)
            end_ns = getattr(f, "end_ns", None)
            if stamp is not None and end_ns is not None \
                    and stamp[1] == f.end_aware:
                return int(end_ns[i]) - stamp[0] > limit_ns
            return f.end[i] - value > limit_td

        def trigger(t, d, stop):
            deadline = t + np.timedelta64(4, "h")
            stamp = _stamp_ns(t)
            deadline_ns = stamp[0] + 4 * 3_600_000_000_000 \
                if stamp is not None else None
            if self.trigger_kind == "setup_close":
                # Paul setups lane: measured solo entry — first
                # M5 close at/after the setup close (fresh HTF
                # level rejection is its own trigger).
                i = _ss(m5, t, "left")
                if i >= len(m5.c) or _late(
                        m5, i, t,
                        4 * 3_600_000_000_000
                        + 96 * 3_600_000_000_000,
                        np.timedelta64(4, "h") + _STALE_EXTRA):
                    return None  # stale setup, dead-feed gap
                a = _ss(m5, t, "right")
                seg = m5.c[a:i + 1]
                seg_x = m5.lo[a:i + 1] if d > 0 else m5.h[a:i + 1]
                if len(seg) and (((seg - stop) * d <= 0).any()
                                 or ((seg_x - stop) * d
                                     <= 0).any()):
                    return None  # stop crossed intrabar
                return i, float(m5.c[i]), None
            if self.trigger_kind == "ha_m5":
                a = _ss(m5, t, "right")
                m5_ns = m5.end_ns if stamp is not None \
                    and m5.end_ns is not None \
                    and stamp[1] == m5.end_aware else None
                for k in range(a, len(m5.c)):
                    if m5_ns is not None:
                        if m5_ns[k] > deadline_ns:
                            return None
                    elif m5.end[k] > deadline:
                        return None
                    if (m5.c[k] - stop) * d <= 0 or \
                            (m5.lo[k] <= stop if d > 0
                             else m5.h[k] >= stop):
                        return None  # stop crossed intrabar
                    if not np.isfinite([ha_o[k], ha_h[k],
                                        ha_l[k], ha_c[k]]).all():
                        continue
                    rng = max(ha_h[k] - ha_l[k], 1e-12)
                    if (ha_c[k] - ha_o[k]) * d <= 0:
                        continue
                    opp = (ha_h[k] - max(ha_o[k], ha_c[k])) if d > 0 \
                        else (min(ha_o[k], ha_c[k]) - ha_l[k])
                    if opp <= 0.25 * rng:
                        return k, float(m5.c[k]), None
                return None
            if self.trigger_kind in ("m1_bos_close",
                                     "m1_bos_retest"):
                # Same sequenced trigger (first M1 BOS after
                # the setup within 4h, opposite BOS first
                # kills); only the ENTRY differs.
                m1 = fr["M1"]
                if bos1_t_ns is not None and stamp is not None \
                        and stamp[1] == m1.end_aware:
                    j = int(np.searchsorted(
                        bos1_t_ns, stamp[0], side="right"))
                    ev_t, ev_deadline = bos1_t_ns, deadline_ns
                else:
                    j = int(np.searchsorted(
                        bos1_t, t, side="right"))
                    ev_t, ev_deadline = bos1_t, deadline
                trig = None
                while j < len(bos1) and ev_t[j] <= ev_deadline:
                    if bos1[j][1] != d:
                        return None
                    trig = bos1[j][0]
                    break
                if trig is None:
                    return None
                self._entry_stats["triggered"] += 1
                if self.trigger_kind == "m1_bos_close":
                    # Entry at the BOS bar's own close, on the
                    # M1 scan clock.  A close beyond the stop
                    # between setup and BOS kills, same as the
                    # M5-close form's segment check.
                    a = _ss(m1, t, "right")
                    seg = m1.c[a:trig]
                    seg_x = m1.lo[a:trig] if d > 0 else m1.h[a:trig]
                    if len(seg) and (((seg - stop) * d <= 0).any()
                                     or ((seg_x - stop) * d
                                         <= 0).any()):
                        return None
                    self._entry_stats["filled"] += 1
                    return trig, float(m1.c[trig]), \
                        (m1.df, trig, _TIMEOUT * 5,
                         float(m1.c[trig]))
                # Retest limit at the broken swing level.  The
                # limit can only exist from the first M5 close
                # at/after the BOS (the live M5 scan places
                # it); fills are M1 touches after that, within
                # 4h of the BOS close.  An M1 close beyond the
                # stop before the touch cancels; a fill bar
                # that also reaches the stop is refused
                # (stop-first honesty, never a graded fill).
                level = next(
                    (lv for i2, d2, lv in bos1_lv
                     if i2 == trig and d2 == d), None)
                if level is None or not math.isfinite(level) \
                        or (level - stop) * d <= 0:
                    return None
                place = _ss(m5, m1.end[trig], "left")
                if place >= len(m5.c) or _late(
                        m5, place, m1.end[trig],
                        5 * 60_000_000_000,
                        np.timedelta64(5, "m")):
                    return None
                a = _ss(m5, t, "right")
                seg = m5.c[a:place]
                if len(seg) and ((seg - stop) * d <= 0).any():
                    return None
                # M1 closes beyond the stop between setup and
                # BOS kill too (the M1-close form already did;
                # the retest form only read M5 closes).
                a1 = _ss(m1, t, "right")
                seg1 = m1.c[a1:trig]
                if len(seg1) and ((seg1 - stop) * d <= 0).any():
                    return None
                fill_deadline = m1.end[trig] \
                    + np.timedelta64(4, "h")
                fill_ns = int(m1.end_ns[trig]) \
                    + 4 * 3_600_000_000_000 \
                    if m1.end_ns is not None else None
                k = _ss(m1, m5.end[place], "right")
                while k < len(m1.c) and (
                        m1.end_ns[k] <= fill_ns
                        if fill_ns is not None
                        else m1.end[k] <= fill_deadline):
                    if (m1.c[k] - stop) * d <= 0:
                        return None  # stop close cancels
                    touched = m1.lo[k] <= level if d > 0 \
                        else m1.h[k] >= level
                    if touched:
                        if (m1.lo[k] <= stop if d > 0
                                else m1.h[k] >= stop):
                            return None
                        fill = min(float(m1.o[k]), level) \
                            if d > 0 else \
                            max(float(m1.o[k]), level)
                        if (fill - stop) * d <= 0:
                            return None
                        # Entry index is the first M5 close
                        # at/after the FILL, and a fill after
                        # the scan end is future knowledge:
                        # the candidate minted at placement
                        # used a fill that had not happened.
                        fill_idx = _ss(m5, m1.end[k], "left")
                        if fill_idx >= len(m5.c) or _late(
                                m5, fill_idx, m1.end[k],
                                5 * 60_000_000_000,
                                np.timedelta64(5, "m")):
                            return None
                        self._entry_stats["filled"] += 1
                        return fill_idx, float(level), \
                            (m1.df, k, _TIMEOUT * 5, fill)
                    k += 1
                return None  # unfilled: no candidate
            if self.trigger_kind == "m5_bos":
                events, times_ev, ev_fr = bos5, bos5_t, m5
                times_ns = bos5_t_ns
            else:
                events, times_ev, ev_fr = bos1, bos1_t, fr["M1"]
                times_ns = bos1_t_ns
            if times_ns is not None and stamp is not None \
                    and stamp[1] == ev_fr.end_aware:
                j = int(np.searchsorted(
                    times_ns, stamp[0], side="right"))
                ev_t, ev_deadline = times_ns, deadline_ns
            else:
                j = int(np.searchsorted(
                    times_ev, t, side="right"))
                ev_t, ev_deadline = times_ev, deadline
            trig = None
            while j < len(events) and ev_t[j] <= ev_deadline:
                if events[j][1] != d:
                    return None
                trig = events[j][0]
                break
            if trig is None:
                return None
            a = _ss(m5, t, "right")
            # Entry is the first M5 close AT/AFTER the BOS bar
            # ends.  The old closed_idx mapping entered at the
            # M5 bar that closed BEFORE an intra-bar M1 BOS —
            # a stale fill known before the trigger existed,
            # and a future setup/BOS mapped back onto the last
            # M5 bar as a live candidate (play5b audit).
            idx = _ss(m5, ev_fr.end[trig], "left")
            if idx >= len(m5.c) or idx < a:
                return None
            # The entry bar must be the M5 bar containing the
            # BOS: a scan gap mapping the BOS onto a close days
            # later is a stale fill, not the measured entry.
            if _late(m5, idx, ev_fr.end[trig],
                     5 * 60_000_000_000,
                     np.timedelta64(5, "m")):
                return None
            seg = m5.c[a:idx]
            seg_x = m5.lo[a:idx] if d > 0 else m5.h[a:idx]
            if len(seg) and (((seg - stop) * d <= 0).any()
                             or ((seg_x - stop) * d <= 0).any()):
                return None
            return idx, float(m5.c[idx]), None

        try:
            # Materialize (round14): a generator collector
            # flipped instrument/identity between yields,
            # after every entry gate had passed.  Pin
            # judges/vocab (play15c): collector rebinding
            # them mid-scan restores before re-judging.
            import sys
            with _pinned_machinery(
                    sys.modules[__name__],
                    sys.modules[
                        "goldenswing.playbooks.signal_sanity"]):
                raw_setups = list(
                    self._setups(fr) or [])[:100000]
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException as exc:  # noqa: BLE001 — fail closed
            self.last_error = safe_error_text(exc)
            return []
        instrument = getattr(ctx, "instrument", None) \
            if ctx is not None else None
        if not self._identity_ok() \
                or type(self.trigger_kind) is not str \
                or self.trigger_kind not in _TRIGGER_KINDS \
                or type(self.bias_kind) is not str \
                or self.bias_kind not in _BIAS_KINDS \
                or type(instrument) is not str \
                or instrument not in ("XAUUSD", "GC=F"):
            self.last_error = "collector rebound scan identity"
            return []
        # Frame-meta/scale recheck (play15c): collector
        # mutated threaded attrs to a foreign/encoded
        # claim after the entry gate had passed.
        for tf, df in need.items():
            if df is None:
                continue
            times = pd.DatetimeIndex(df["time"])
            at = int(times.searchsorted(scan_end,
                                         side="right")) - 1
            if at < 0 or not frame_meta_ok(df, tf) \
                    or not scale_coherent(
                        anchor,
                        [float(df["close"].iloc[at])]):
                self.last_error = (
                    f"foreign-scale/meta frame: {tf}")
                return []
        # Every threaded frame must actually be its labelled
        # TF (checked after setup collection so a collector
        # defect still surfaces as itself): a mislabelled HTF
        # frame is lookahead/stale bias, never a candidate.
        relevant = {"M5"}
        relevant |= {"H4"} if self.bias_kind in ("ha", "h4_ema") \
            else {"D1", "H4"}
        if self.shape in ("cisd", "cloud", "fib", "ifvg", "bpr",
                          "eqraid", "divergence", "stochrsi") \
                or self.shape.startswith("ind:") \
                or getattr(self, "paul_shape", ""):
            relevant.add("M15")
        if self.shape == "cloud":
            relevant.add("H1")
        if self.shape == "macd" or self.trigger_kind in (
                "m1_bos", "m1_bos_close", "m1_bos_retest"):
            relevant.add("M1")
        if self.base_tf:
            relevant.add(self.base_tf)
        if self.shape.startswith(("candle:", "candleha:")):
            relevant.add(self.shape.split(":")[1])
        if getattr(self, "paul_shape", "") == "fresh":
            relevant |= {"H4", "D1"}
        # Every threaded frame present must be its labelled
        # TF, not only the ones this shape reads (round8):
        # a fake clock in the declared context satisfied the
        # presence gate and, for registry shapes, was threaded
        # into the base playbook as a vote.
        # perf20b: spacing verdict cached by the prep
        # content key (frames just prepped above, same trust
        # as the BOS/ATR key rides); unhashable computes
        # direct.  Identical verdict, median paid once.
        bad_tf = []
        for tf, frame in fr.items():
            if frame._key is not None:
                ok_tf = _cached(
                    ("spacing", tf, frame._key),
                    lambda tf=tf, frame=frame: _spacing_ok(
                        tf, frame.df, end_ns=frame.end_ns))
            else:
                ok_tf = _spacing_ok(
                    tf, frame.df, end_ns=frame.end_ns)
            if not ok_tf:
                bad_tf.append(tf)
        if bad_tf:
            self.last_error = (f"mislabelled frame spacing: "
                               f"{bad_tf}")
            return []
        setups, seen_setups = [], set()
        # perf17b: scan-clock facts hoisted out of the
        # per-setup loop (rebuilt per setup before).
        scan_end = fr[scan_tf].end[-1]
        scan_tz = pd.Timestamp(scan_end).tzinfo
        scan_aware = scan_tz is not None
        scan_median = float(np.median(fr[scan_tf].c))
        for setup in raw_setups or []:
            try:
                t, d_raw, stop_raw = setup[0], setup[1], setup[2]
                price = setup[3] if len(setup) > 3 else None
                tgt = setup[4] if len(setup) > 4 else None
            except (TypeError, IndexError, KeyError):
                continue
            d = _exact_dir(d_raw)
            stop = _finite_pos(stop_raw)
            # Setup time must be a real timestamp on the scan
            # clock: a string/int crashed the scan, a naive
            # stamp against an aware clock is unorderable.
            try:
                if type(t) is not pd.Timestamp:
                    t = pd.Timestamp(t) if isinstance(
                        t, (pd.Timestamp, np.datetime64)) or \
                        hasattr(t, "tzinfo") else None
            except (TypeError, ValueError, OverflowError):
                t = None
            if t is not None and not pd.isna(t):
                t_aware = t.tzinfo is not None
                if t_aware != scan_aware:
                    t = None
                elif t_aware and t.tzinfo is not scan_tz:
                    t = t.tz_convert(scan_tz)
            price_v = _finite_pos(price) \
                if price is not None else None
            tgt_v = _finite_pos(tgt) if tgt is not None else None
            if d == 0 or stop is None or t is None \
                    or pd.isna(t) or t > scan_end \
                    or (price is not None and price_v is None) \
                    or (tgt is not None and tgt_v is None) \
                    or (price_v is not None
                        and (price_v - stop) * d <= 0) \
                    or (price_v is not None and tgt_v is not None
                        and (tgt_v - price_v) * d <= 0) \
                    or not 0.5 * scan_median <= stop \
                    <= 2.0 * scan_median \
                    or (price_v is not None and not
                        0.5 * scan_median <= price_v
                        <= 2.0 * scan_median):
                # Foreign-scale setup on this chart (round10).
                continue  # junk/future/dead setup mints nothing
            key = (t.value, d, stop,
                   None if tgt is None else float(tgt))
            if key in seen_setups:
                continue  # duplicate vote, one candidate
            seen_setups.add(key)
            setups.append((t, d, stop, price, tgt))
        setups.sort(key=lambda r: r[0])
        # perf17b: M5 ATR cached by the frame's content key —
        # every earner on the same close recomputed the same
        # 10k-bar Wilder series.  Read-only below.
        def _atr_frozen():
            arr = atr_series(m5.h, m5.lo, m5.c)
            if isinstance(arr, np.ndarray):
                arr.setflags(write=False)
            return arr

        atr = _cached(("atr", m5._key), _atr_frozen) \
            if m5._key is not None \
            else atr_series(m5.h, m5.lo, m5.c)
        times = pd.DatetimeIndex(scandf["time"])
        out: list[Candidate] = []
        active_until = -1
        for setup in setups:
            t, d, stop = setup[0], setup[1], setup[2]
            setup_target = setup[4]
            if not self._bias_ok(fr, t, d):
                continue
            got = trigger(t, d, stop)
            if got is None:
                continue
            i, entry, sim_spec = got
            if self.trigger_kind == "setup_close" \
                    and fr["M5"].end[i] > t \
                    and not self._bias_ok(fr, fr["M5"].end[i], d):
                continue  # bias read at entry, not only setup
            if i <= active_until or i >= len(scandf) \
                    or _finite_pos(entry) is None \
                    or not 0.5 * scan_median <= entry \
                    <= 2.0 * scan_median:
                continue
            risk = (entry - stop) * d
            if not math.isfinite(risk) \
                    or risk <= entry * 1e-9 or risk > entry \
                    or self.spread / risk > 0.10:
                # Epsilon risk at spread=0 passed the friction
                # ratio and minted degenerate geometry the
                # emission filter then dropped after
                # active_until was set (round9).
                continue
            if setup_target is not None:
                target = float(setup_target)
                if (target - entry) * d <= entry * 1e-9:
                    continue
            else:
                target = entry + d * self.target_r * risk
            if _finite_pos(target) is None \
                    or (target - entry) * d <= entry * 1e-9 \
                    or (target - entry) * d > entry:
                continue
            if sim_spec is None:
                sdf, sidx, stimeout, sentry = \
                    scandf, i, _TIMEOUT, float(entry)
            else:
                sdf, sidx, stimeout, sentry = sim_spec
            trig = Trigger(self.shape, sidx, d, float(sentry),
                           float(stop), float(target))
            # simulate() divides by (sentry-stop)*d — on the
            # retest path sentry is the M1 fill, not the
            # level entry `risk` was measured on.
            sim_risk = (float(sentry) - stop) * d
            if not math.isfinite(sim_risk) or sim_risk <= 0:
                continue
            sim = simulate(sdf, trig, spread=self.spread,
                           timeout=stimeout)
            if sim is None:
                if sidx != len(sdf) - 1:
                    continue
                sim = {"r": -self.spread / sim_risk, "exit": sidx,
                       "why": "open"}
            # Validate the sim result BEFORE active_until:
            # a junk exit/R/why was dropped by the emission
            # filter only after blocking every later honest
            # setup, and int()/float() coercion fabricated
            # indices from bool/text (round9; earner parity).
            if not isinstance(sim, dict):
                continue
            sim_r = sim.get("r")
            sim_exit = sim.get("exit")
            if type(sim_r) not in (int, float) \
                    or not math.isfinite(float(sim_r)) \
                    or abs(float(sim_r)) > 1e6 \
                    or type(sim_exit) is not int \
                    or not sidx <= sim_exit < len(sdf) \
                    or not clean_text(sim.get("why"), limit=128):
                continue
            exit_idx, why = sim_exit, sim["why"]
            if why in ("timeout", "data_end") \
                    and exit_idx == len(sdf) - 1 \
                    and sidx + 1 + stimeout > len(sdf):
                why = "open"
            if sim_spec is not None and scan_tf == "M5":
                # retest: exit was simulated on M1 bars; map
                # back to the M5 scan clock for non-overlap
                exit_idx = min(
                    _ss(m5, fr["M1"].end[exit_idx], "left"),
                    len(scandf) - 1)
            atr_idx = i if scan_tf == "M5" else min(
                _ss(m5, fr["M1"].end[i], "left"),
                len(m5.c) - 1)
            atr_i = float(atr[atr_idx])
            if not math.isfinite(atr_i) or atr_i <= 0 \
                    or atr_i > entry \
                    or atr_i <= entry * 1e-9:
                continue
            active_until = exit_idx
            legs = floor_legs(entry, stop, target, d, atr_i)
            ev = {"trigger": self.shape, "bias": self.bias_kind,
                  "ltf_trigger": self.trigger_kind,
                  "measured": self.measured}
            context = {
                "entry": entry, "stop": stop, "target": target,
                "targets": [target], "direction": d, **legs,
                self.name: ev, "score": SLEEVE_BASE_SCORE,
                "score_kind": "sleeve_placeholder",
                "assessment": {
                    "verdict": ("signal" if legs["floor_passed"]
                                else "rejected"),
                    "render": (
                        f"{self.name} {'LONG' if d > 0 else 'SHORT'}"
                        f" @ {entry:.2f} stop {stop:.2f} target "
                        f"{target:.2f} "
                        f"({(target - entry) * d / risk:.2f}R) — "
                        f"{self.measured}"),
                },
            }
            sig = GoldenSignal(
                index=i, timestamp=times[i], direction=d,
                score=SLEEVE_BASE_SCORE, kind=self.name,
                factors=[self.name, self.shape],
                entry_zone=(entry, entry), entry_ref=entry,
                invalidation=stop, targets=[target], atr=atr_i)
            sig.live_context = dict(context)
            out.append(Candidate(
                playbook=self.name,
                outcome=Outcome(
                    signal=sig, entry_index=i, exit_index=exit_idx,
                    exit_reason=why, r_net=float(sim["r"]),
                    hold_bars=exit_idx - i,
                    # Configurable spread: stamp per trade,
                    # never a universal scalar downstream.
                    r_gross=float(sim["r"])
                    + self.spread / sim_risk,
                    r_risk_usd=float(sim_risk),
                    precharged_spread_usd=float(self.spread)),
                base_score=SLEEVE_BASE_SCORE,
                thesis=context["assessment"]["render"]
                + f"; exit {why} {sim['r']:+.3f}R net",
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        # Measured on gold: EURUSD facts verify nothing here
        # (round8; ctx=None stays facts-only).
        instrument = getattr(ctx, "instrument", None) \
            if ctx is not None else None
        if ctx is not None and (
                type(instrument) is not str
                or instrument not in ("XAUUSD", "GC=F")):
            return False, (
                f"validated universe is gold, "
                f"got {safe_echo(instrument)}")
        c = context or getattr(signal, "live_context", None) or {}
        if not isinstance(c, dict) \
                or type(self.name) is not str:
            return False, "setup facts are not a mapping"
        try:
            c = _plain_copy(c)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            return False, "setup facts unreadable"
        if not secret_free_facts(c):
            return False, "setup facts carry a credential"
        if not facts_keys_ok(
                c, ("entry", "stop", "target", "direction",
                    self.name)):
            return False, "setup facts are not a mapping"
        need = ("entry", "stop", "target", "direction", self.name)
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        if not isinstance(c[self.name], dict):
            return False, "setup evidence is not a mapping"
        if _finite_pos(self.target_r) is None:
            return False, "target_r is not a finite positive R"
        if not self._identity_ok():
            return False, "instance identity shadowed"
        ev = c[self.name]
        for key, want in (("trigger", self.shape),
                          ("bias", self.bias_kind),
                          ("ltf_trigger", self.trigger_kind)):
            if type(ev.get(key)) is not str \
                    or ev.get(key) != want:
                return False, (
                    f"evidence {key} {safe_echo(ev.get(key))} "
                    f"!= {safe_echo(want)}")
        d = _exact_dir(c["direction"])
        if d == 0:
            return False, "direction must be exactly +/-1"
        entry = _finite_pos(c["entry"])
        stop = _finite_pos(c["stop"])
        target = _finite_pos(c["target"])
        if entry is None or stop is None or target is None:
            return False, "entry/stop/target must be finite prices"
        risk = (entry - stop) * d
        if risk <= 0:
            return False, f"stop on the wrong side (risk {risk:.4f})"
        ctx_df = getattr(ctx, "df", None) \
            if ctx is not None else None
        if signal is not None and ctx_df is not None \
                and not frame_scale_ok(entry, ctx_df,
                               index=getattr(signal, "index", None)):
            return False, "entry off the chart scale"
        # The context dict cannot vouch for a different
        # signal: stored facts must match the claimed one.
        if signal is not None and (
                type(getattr(signal, "kind", None)) is not str
                or getattr(signal, "kind", None) != self.name \
                    or _exact_dir(getattr(signal, "direction",
                                          None)) != d \
                    or _finite_pos(getattr(signal, "entry_ref",
                                           None)) != entry \
                    or _finite_pos(getattr(signal, "invalidation",
                                           None)) != stop \
                    or type(getattr(signal, "targets", None))
                    not in (list, tuple)
                    or not signal.targets \
                    or _finite_pos(signal.targets[0]) != target):
            return False, "signal facts != context facts"
        if self.shape == "fib":
            if (target - entry) * d <= 0:
                return False, "ext1618 target behind entry"
            return True, ""
        if abs((target - entry) * d
               - self.target_r * risk) > 1e-6 * risk:
            return False, "target != 1.5R — the measured shape"
        return True, ""

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or type(t) not in (
                int, np.int8, np.int16, np.int32, np.int64) \
                or not sound_ohlc_frame(df) \
                or t < 0 or t >= len(df):
            return []
        t = int(t)
        sub = df.iloc[:t + 1]
        ctx = EngineContext(df=sub, states=[], years=0.0)
        return [cand.outcome.signal
                for cand in self.candidates(ctx)
                if cand.signal_index == t]


class MacdHierM1Playbook(_HierarchyBase):
    name = "macd_hier_m1"
    shape = "macd"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.113R PF 0.825 n=132 halves -0.224/-0.002 wire=FAIL (stale-fill number superseded)'
    description = ("MACD engine setups inside D1+H4 EMA200 bias "
                   "with sequenced M1 BOS trigger")
    context_description = (
        "M5 clock. Fires only where a MACD-engine setup completes "
        "the hierarchy sequence; without threaded M1/H4/D1 frames "
        "it produces nothing.")


class CisdHaHierPlaybook(_HierarchyBase):
    name = "cisd_ha_hier"
    shape = "cisd"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "HA hierarchy +0.189R n=50 (hierarchy lane)"
    description = ("CISD setups inside H4 Heikin Ashi bias with "
                   "M5 Heikin Ashi trigger sequence")
    context_description = (
        "M5 clock. Without threaded M15/H4/D1 frames it produces "
        "nothing.")


class CloudHierM1Playbook(_HierarchyBase):
    name = "cloud_hier_m1"
    shape = "cloud"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.002R PF 0.997 n=36 halves +0.189/-0.193 wire=FAIL (stale-fill number superseded)'
    description = ("Ichimoku cloud-break setups inside D1+H4 "
                   "EMA200 bias with M1 BOS trigger sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")


class CloudHaHierPlaybook(_HierarchyBase):
    name = "cloud_ha_hier"
    shape = "cloud"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "HA hierarchy +0.192R n=30 thin (hierarchy lane)"
    description = ("Cloud-break setups inside H4 Heikin Ashi bias "
                   "with M5 Heikin Ashi trigger sequence")
    context_description = (
        "M5 clock. Without threaded M15/H1/H4/D1 frames it "
        "produces nothing.")


class FibHierM1Playbook(_HierarchyBase):
    name = "fib_hier_m1"
    shape = "fib"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.037R PF 0.951 n=80 halves -0.191/+0.117 wire=FAIL (stale-fill number superseded)'
    description = ("Fib continuation (50-61.8% hold) inside "
                   "D1+H4 EMA200 bias with M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


# Hierarchy2 lane 2026-12-12: remaining single-clock registry
# shapes measured hierarchically (scripts/hierarchy2_variants.py,
# predeclared, wire rule exp>0 both halves n>=30 and exp>solo).
# Four earners; thin shapes retracement/v_reversal/two_touch/
# ob_retest still thin after extended approaches — named in
# record, not wired, not dead.


class SweepReversalHaHierPlaybook(_HierarchyBase):
    name = "sweep_reversal_ha_hier"
    shape = "sweep_reversal"
    base_cls = SweepReversalPlaybook
    base_tf = "H1"
    base_route = "h1_roster"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = ("HA hierarchy +0.116R n=36 halves "
                "+0.065/+0.168 (hierarchy2 lane); solo -0.035R")
    description = ("Sweep-reversal setups inside H4 Heikin Ashi "
                   "bias with M5 Heikin Ashi trigger sequence")
    context_description = (
        "M5 clock. Without threaded H1/H4/D1 frames it "
        "produces nothing.")


class InversionHierM1Playbook(_HierarchyBase):
    name = "inversion_hier_m1"
    shape = "inversion"
    base_cls = InversionPlaybook
    base_tf = "H1"
    base_route = "h1_roster"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.260R PF 1.539 n=30 halves +0.367/+0.153 wire=pass (stale-fill number superseded)'
    description = ("Inversion setups inside D1+H4 EMA200 bias "
                   "with sequenced M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/H1/H4/D1 frames it "
        "produces nothing.")


class QmM5HierM1Playbook(_HierarchyBase):
    name = "qm_m5_hier_m1"
    shape = "qm_m5"
    base_cls = QMM5Playbook
    base_tf = "M5"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.148R PF 0.778 n=37 halves -0.474/+0.161 wire=FAIL (stale-fill number superseded)'
    description = ("QM M5 setups inside D1+H4 EMA200 bias with "
                   "sequenced M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/H4/D1 frames it "
        "produces nothing.")


class OwnerShapeHaHierPlaybook(_HierarchyBase):
    name = "owner_shape_ha_hier"
    shape = "owner_shape"
    base_cls = OwnerShapePlaybook
    base_tf = "M15"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = ("HA hierarchy +0.458R n=33 halves "
                "+0.395/+0.516 (hierarchy2 lane); solo +0.164R")
    description = ("Owner-shape setups inside H4 Heikin Ashi "
                   "bias with M5 Heikin Ashi trigger sequence")
    context_description = (
        "M5 clock. Without threaded M15/H4/D1 frames it "
        "produces nothing.")


class IfvgHierM1Playbook(_HierarchyBase):
    name = "ifvg_hier_m1"
    shape = "ifvg"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.070R PF 1.121 n=63 halves +0.197/-0.053 wire=FAIL (stale-fill number superseded)'
    description = ("M15 inversion-FVG setups inside D1+H4 "
                   "EMA200 bias with M1 BOS trigger sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class RsiDivCounterM1Playbook(_HierarchyBase):
    name = "rsi_div_counter_m1"
    shape = "divergence"
    bias_kind = "ema_counter"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.050R PF 1.086 n=111 halves +0.023/+0.076 wire=pass (stale-fill number superseded)'
    description = ("M15 RSI divergence against D1+H4 EMA200 "
                   "bias, M1 BOS trigger in trade direction")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class StochrsiHierM1Playbook(_HierarchyBase):
    name = "stochrsi_hier_m1"
    shape = "stochrsi"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.115R PF 1.207 n=155 halves +0.012/+0.217 wire=pass (stale-fill number superseded)'
    description = ("M15 StochRSI 80/20 cross setups inside "
                   "D1+H4 EMA200 bias with M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class RsiCrossHierM1Playbook(_HierarchyBase):
    name = "rsi_cross_hier_m1"
    shape = "ind:rsi_cross"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.228R PF 1.445 n=34 halves +0.445/+0.011 wire=pass (stale-fill number superseded)'
    description = ("M15 rsi_cross indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class Rsi50HierM1Playbook(_HierarchyBase):
    name = "rsi_50_hier_m1"
    shape = "ind:rsi_50"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.042R PF 0.932 n=160 halves -0.218/+0.133 wire=FAIL (stale-fill number superseded)'
    description = ("M15 rsi_50 indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class StochHierM1Playbook(_HierarchyBase):
    name = "stoch_hier_m1"
    shape = "ind:stoch_cross"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.073R PF 0.885 n=103 halves -0.096/-0.050 wire=FAIL (stale-fill number superseded)'
    description = ("M15 stoch_cross indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class CciHierM1Playbook(_HierarchyBase):
    name = "cci_hier_m1"
    shape = "ind:cci_cross"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.086R PF 0.865 n=134 halves -0.092/-0.080 wire=FAIL (stale-fill number superseded)'
    description = ("M15 cci_cross indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class VwapHierM1Playbook(_HierarchyBase):
    name = "vwap_hier_m1"
    shape = "ind:vwap_reclaim"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.130R PF 0.803 n=142 halves -0.115/-0.145 wire=FAIL (stale-fill number superseded)'
    description = ("M15 vwap_reclaim indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class PocHierM1Playbook(_HierarchyBase):
    name = "poc_hier_m1"
    shape = "ind:poc_reclaim"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.001R PF 0.999 n=79 halves -0.064/+0.061 wire=FAIL (stale-fill number superseded)'
    description = ("M15 poc_reclaim indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class KeltnerHierM1Playbook(_HierarchyBase):
    name = "keltner_hier_m1"
    shape = "ind:keltner_break"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.108R PF 1.199 n=50 halves -0.058/+0.275 wire=FAIL (stale-fill number superseded)'
    description = ("M15 keltner_break indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class BbSqueezeHierM1Playbook(_HierarchyBase):
    name = "bb_squeeze_hier_m1"
    shape = "ind:bb_squeeze_break"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.034R PF 1.058 n=45 halves +0.339/-0.257 wire=FAIL (stale-fill number superseded)'
    description = ("M15 bb_squeeze_break indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class DonchianHierM1Playbook(_HierarchyBase):
    name = "donchian_hier_m1"
    shape = "ind:donchian_break"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.009R PF 0.983 n=59 halves +0.043/-0.059 wire=FAIL (stale-fill number superseded)'
    description = ("M15 donchian_break indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class AdxHaHierPlaybook(_HierarchyBase):
    name = "adx_ha_hier"
    shape = "ind:adx_trend_pullback"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "hierarchy +0.139R PF 1.29 n=37 halves +0.216/+0.065 (HA bias+trigger) (indicators lane)"
    description = ("M15 adx_trend_pullback indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")

class SupertrendHierM1Playbook(_HierarchyBase):
    name = "supertrend_hier_m1"
    shape = "ind:supertrend_flip"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.082R PF 0.86 n=38 halves -0.208/+0.044 wire=FAIL (stale-fill number superseded)'
    description = ("M15 supertrend_flip indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class EmaCrossHierM1Playbook(_HierarchyBase):
    name = "ema_cross_hier_m1"
    shape = "ind:ema_cross_9_21"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.026R PF 1.045 n=59 halves +0.058/-0.005 wire=FAIL (stale-fill number superseded)'
    description = ("M15 ema_cross_9_21 indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class WilliamsHierM1Playbook(_HierarchyBase):
    name = "williams_hier_m1"
    shape = "ind:williams_r"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.121R PF 1.219 n=192 halves +0.172/+0.071 wire=pass (stale-fill number superseded)'
    description = ("M15 williams_r indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class AroonHierM1Playbook(_HierarchyBase):
    name = "aroon_hier_m1"
    shape = "ind:aroon_cross"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.126R PF 0.807 n=55 halves -0.120/-0.132 wire=FAIL (stale-fill number superseded)'
    description = ("M15 aroon_cross indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class SarHierM1Playbook(_HierarchyBase):
    name = "sar_hier_m1"
    shape = "ind:sar_flip"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.072R PF 1.133 n=108 halves -0.052/+0.196 wire=FAIL (stale-fill number superseded)'
    description = ("M15 sar_flip indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class HullHaHierPlaybook(_HierarchyBase):
    name = "hull_ha_hier"
    shape = "ind:hull_slope"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "hierarchy +0.038R PF 1.07 n=164 halves +0.074/+0.002 thin (HA bias+trigger) (indicator-depth lane)"
    description = ("M15 hull_slope indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class RocHierM1Playbook(_HierarchyBase):
    name = "roc_hier_m1"
    shape = "ind:roc_zero"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.108R PF 0.834 n=169 halves -0.254/+0.037 wire=FAIL (stale-fill number superseded)'
    description = ("M15 roc_zero indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class TsiHierM1Playbook(_HierarchyBase):
    name = "tsi_hier_m1"
    shape = "ind:tsi_cross"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.138R PF 1.252 n=129 halves +0.105/+0.170 wire=pass (stale-fill number superseded)'
    description = ("M15 tsi_cross indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class AoHierM1Playbook(_HierarchyBase):
    name = "ao_hier_m1"
    shape = "ind:ao_zero"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.067R PF 0.894 n=60 halves -0.025/-0.108 wire=FAIL (stale-fill number superseded)'
    description = ("M15 ao_zero indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class MacdHistHierM1Playbook(_HierarchyBase):
    name = "macd_hist_hier_m1"
    shape = "ind:macd_hist_flip"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.214R PF 1.414 n=115 halves +0.200/+0.228 wire=pass (stale-fill number superseded)'
    description = ("M15 macd_hist_flip indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class BbReversionCounterM1Playbook(_HierarchyBase):
    name = "bb_reversion_counter_m1"
    shape = "ind:bb_reversion"
    bias_kind = "ema_counter"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.033R PF 1.056 n=90 halves -0.080/+0.146 wire=FAIL (stale-fill number superseded)'
    description = ("M15 bb_reversion indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class PivotHierM1Playbook(_HierarchyBase):
    name = "pivot_hier_m1"
    shape = "ind:pivot_reclaim"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.375R PF 1.857 n=64 halves +0.352/+0.399 wire=pass (stale-fill number superseded)'
    description = ("M15 pivot_reclaim indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class ObvHaHierPlaybook(_HierarchyBase):
    name = "obv_ha_hier"
    shape = "ind:obv_ema"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "hierarchy +0.135R PF 1.26 n=175 halves +0.040/+0.229 (HA bias+trigger) (indicator-depth lane)"
    description = ("M15 obv_ema indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")

# Candle-hier lane 2026-12-12: candlestick setups in hierarchy
# sequence (scripts/candle_hier_variants.py predeclared);
# chart-pattern hierarchy earned nothing vs solo, named in
# lane record.  One best wireable variant per earning shape.

class BearishEngulfingH1HierM1Playbook(_HierarchyBase):
    name = "bearish_engulfing_h1_hier_m1"
    shape = "candle:H1:bearish_engulfing"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.248R PF 1.505 n=35 halves +0.257/+0.239 wire=pass (stale-fill number superseded)'
    description = ("candle:H1:bearish_engulfing candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class TweezerTopH1HierPlaybook(_HierarchyBase):
    name = "tweezer_top_h1_hier"
    shape = "candle:H1:tweezer_top"
    bias_kind = "ema"
    trigger_kind = "m5_bos"
    measured = 'hierarchy m5_bos causal remeasure 2026-12-15 +0.067R PF 1.111 n=29 halves +0.149/-0.011 wire=FAIL (stale-fill number superseded)'
    description = ("candle:H1:tweezer_top candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class BearishEngulfingM15HierM1Playbook(_HierarchyBase):
    name = "bearish_engulfing_m15_hier_m1"
    shape = "candle:M15:bearish_engulfing"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.030R PF 1.05 n=143 halves +0.019/+0.040 wire=pass (stale-fill number superseded)'
    description = ("candle:M15:bearish_engulfing candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class BearishHaramiM15HierM1Playbook(_HierarchyBase):
    name = "bearish_harami_m15_hier_m1"
    shape = "candle:M15:bearish_harami"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.047R PF 0.924 n=61 halves +0.045/-0.137 wire=FAIL (stale-fill number superseded)'
    description = ("candle:M15:bearish_harami candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class BullishEngulfingM15HaHierPlaybook(_HierarchyBase):
    name = "bullish_engulfing_m15_ha_hier"
    shape = "candle:M15:bullish_engulfing"
    bias_kind = "ha"
    trigger_kind = "m5_bos"
    measured = 'hierarchy m5_bos causal remeasure 2026-12-15 +0.049R PF 1.084 n=91 halves +0.045/+0.053 wire=pass (stale-fill number superseded)'
    description = ("candle:M15:bullish_engulfing candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class DarkCloudM15HierM1Playbook(_HierarchyBase):
    name = "dark_cloud_m15_hier_m1"
    shape = "candle:M15:dark_cloud_cover"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.195R PF 1.371 n=45 halves -0.010/+0.391 wire=FAIL (stale-fill number superseded)'
    description = ("candle:M15:dark_cloud_cover candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HangingManM15HierM1Playbook(_HierarchyBase):
    name = "hanging_man_m15_hier_m1"
    shape = "candle:M15:hanging_man"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.062R PF 1.107 n=71 halves +0.108/+0.017 wire=pass (stale-fill number superseded)'
    description = ("candle:M15:hanging_man candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class MarubozuBearishM15HierM1Playbook(_HierarchyBase):
    name = "marubozu_bearish_m15_hier_m1"
    shape = "candle:M15:marubozu_bearish"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.067R PF 0.896 n=31 halves +0.004/-0.134 wire=FAIL (stale-fill number superseded)'
    description = ("candle:M15:marubozu_bearish candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class ShootingStarM15HierM1Playbook(_HierarchyBase):
    name = "shooting_star_m15_hier_m1"
    shape = "candle:M15:shooting_star"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.022R PF 0.964 n=114 halves +0.019/-0.064 wire=FAIL (stale-fill number superseded)'
    description = ("candle:M15:shooting_star candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class TweezerTopM15HierM1Playbook(_HierarchyBase):
    name = "tweezer_top_m15_hier_m1"
    shape = "candle:M15:tweezer_top"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.284R PF 1.582 n=93 halves +0.272/+0.296 wire=pass (stale-fill number superseded)'
    description = ("candle:M15:tweezer_top candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaThreeBlackCrowsH1HaHierPlaybook(_HierarchyBase):
    name = "ha_three_black_crows_h1_ha_hier"
    shape = "candleha:H1:three_black_crows"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "hierarchy +0.325R PF 2.06 n=34 halves +0.388/+0.263; solo +0.240R (candle-hier lane)"
    description = ("candleha:H1:three_black_crows candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaBearishHaramiM15HierM1Playbook(_HierarchyBase):
    name = "ha_bearish_harami_m15_hier_m1"
    shape = "candleha:M15:bearish_harami"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.058R PF 1.1 n=51 halves -0.023/+0.136 wire=FAIL (stale-fill number superseded)'
    description = ("candleha:M15:bearish_harami candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaHangingManM15HierM1Playbook(_HierarchyBase):
    name = "ha_hanging_man_m15_hier_m1"
    shape = "candleha:M15:hanging_man"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 -0.095R PF 0.852 n=78 halves -0.001/-0.189 wire=FAIL (stale-fill number superseded)'
    description = ("candleha:M15:hanging_man candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaInvertedHammerM15HaHierPlaybook(_HierarchyBase):
    name = "ha_inverted_hammer_m15_ha_hier"
    shape = "candleha:M15:inverted_hammer"
    bias_kind = "ha"
    trigger_kind = "m5_bos"
    measured = 'hierarchy m5_bos causal remeasure 2026-12-15 +0.121R PF 1.218 n=44 halves +0.123/+0.118 wire=pass (stale-fill number superseded)'
    description = ("candleha:M15:inverted_hammer candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaThreeBlackCrowsM15HierM1Playbook(_HierarchyBase):
    name = "ha_three_black_crows_m15_hier_m1"
    shape = "candleha:M15:three_black_crows"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.196R PF 1.381 n=84 halves +0.382/+0.010 wire=pass (stale-fill number superseded)'
    description = ("candleha:M15:three_black_crows candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaThreeWhiteSoldiersM15HaHierPlaybook(_HierarchyBase):
    name = "ha_three_white_soldiers_m15_ha_hier"
    shape = "candleha:M15:three_white_soldiers"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "hierarchy +0.360R PF 1.93 n=39 halves +0.639/+0.096; solo +0.008R (candle-hier lane)"
    description = ("candleha:M15:three_white_soldiers candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaTweezerTopM15HierM1Playbook(_HierarchyBase):
    name = "ha_tweezer_top_m15_hier_m1"
    shape = "candleha:M15:tweezer_top"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.219R PF 1.427 n=44 halves -0.123/+0.562 wire=FAIL (stale-fill number superseded)'
    description = ("candleha:M15:tweezer_top candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class BprHierM1Playbook(_HierarchyBase):
    name = "bpr_hier_m1"
    shape = "bpr"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = 'hierarchy m1_bos causal remeasure 2026-12-15 +0.064R PF 1.112 n=98 halves +0.128/+0.001 wire=pass (stale-fill number superseded)'
    description = ("M15 balanced price range setups inside "
                   "D1+H4 EMA200 bias with M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")



# Remeasure lane 2026-12-15: the play5b causal entry mapping
# (first M5 close at/after the M1 BOS) collapsed most m1_bos
# expectancy measured with the stale fill.  The M5 BOS trigger
# approach (entry at the M5 BOS bar close, causal by
# construction) rescued four wire earners, registered additive;
# originals stay, nothing removed/replaced.
class QmM5HierM5BosPlaybook(QmM5HierM1Playbook):
    name = "qm_m5_hier_m5bos"
    trigger_kind = "m5_bos"
    measured = ('hierarchy m5_bos causal remeasure 2026-12-15 '
                '+0.261R PF 1.545 n=36 halves +0.092/+0.430 '
                'wire=pass (m1_bos form -0.148R wire=FAIL)')
    description = ("QM M5 setups inside D1+H4 EMA200 bias with "
                   "sequenced M5 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M5/H4/D1 frames it "
        "produces nothing.")


class IfvgHierM5BosPlaybook(IfvgHierM1Playbook):
    name = "ifvg_hier_m5bos"
    trigger_kind = "m5_bos"
    measured = ('hierarchy m5_bos causal remeasure 2026-12-15 '
                '+0.191R PF 1.367 n=89 halves +0.337/+0.049 '
                'wire=pass (m1_bos form +0.070R wire=FAIL)')
    description = ("M15 inversion-FVG setups inside D1+H4 "
                   "EMA200 bias with sequenced M5 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M5/M15/H4/D1 frames it "
        "produces nothing.")


class HaBearishHaramiM15HierM5BosPlaybook(
        HaBearishHaramiM15HierM1Playbook):
    name = "ha_bearish_harami_m15_hier_m5bos"
    trigger_kind = "m5_bos"
    measured = ('hierarchy m5_bos causal remeasure 2026-12-15 '
                '+0.156R PF 1.293 n=67 halves +0.042/+0.266 '
                'wire=pass (m1_bos form +0.058R wire=FAIL)')
    description = ("candleha:M15:bearish_harami candlestick "
                   "setup in multi-timeframe hierarchy "
                   "sequence with M5 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M5/M15/H1/H4/D1 frames "
        "it produces nothing.")


class CciHierM5BosPlaybook(CciHierM1Playbook):
    name = "cci_hier_m5bos"
    trigger_kind = "m5_bos"
    measured = ('hierarchy m5_bos causal remeasure 2026-12-15 '
                '+0.071R PF 1.123 n=183 halves +0.012/+0.128 '
                'wire=pass (m1_bos form -0.086R wire=FAIL)')
    description = ("M15 CCI setups inside D1+H4 EMA200 bias "
                   "with sequenced M5 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M5/M15/H4/D1 frames it "
        "produces nothing.")


# Entry-approach lane 2026-12-15: the 28 m1_bos wire-fail
# earners measured under M1-BOS-close entry (M1 native scan)
# and retest-limit entry (resting limit at the broken swing
# level).  Six wire earners rescued, registered additive;
# originals stay, nothing removed/replaced.  Full table in
# gs-entryapp-verify/LANE_RECORD.md.
class KeltnerHierM1ClosePlaybook(KeltnerHierM1Playbook):
    name = "keltner_hier_m1close"
    trigger_kind = "m1_bos_close"
    measured = ('hierarchy m1_bos_close entry-approach '
                '2026-12-15 +0.137R PF 1.257 n=51 halves '
                '+0.139/+0.135 wire=pass (m1_bos M5-close '
                'form +0.108R wire=FAIL)')
    description = ("M15 keltner_break setups inside D1+H4 "
                   "EMA200 bias, entry at the M1 BOS close")
    context_description = (
        "M1 clock. Without threaded M5/M15/H4/D1 frames it "
        "produces nothing.")


class HaBearishHaramiM15HierM1ClosePlaybook(
        HaBearishHaramiM15HierM1Playbook):
    name = "ha_bearish_harami_m15_hier_m1close"
    trigger_kind = "m1_bos_close"
    measured = ('hierarchy m1_bos_close entry-approach '
                '2026-12-15 +0.106R PF 1.189 n=51 halves '
                '+0.076/+0.136 wire=pass (m1_bos M5-close '
                'form +0.058R wire=FAIL)')
    description = ("candleha:M15:bearish_harami setup in "
                   "multi-timeframe hierarchy sequence, entry "
                   "at the M1 BOS close")
    context_description = (
        "M1 clock. Without threaded M5/M15/H4/D1 frames it "
        "produces nothing.")


class BbReversionCounterM1ClosePlaybook(
        BbReversionCounterM1Playbook):
    name = "bb_reversion_counter_m1close"
    trigger_kind = "m1_bos_close"
    measured = ('hierarchy m1_bos_close entry-approach '
                '2026-12-15 +0.065R PF 1.112 n=92 halves '
                '+0.008/+0.122 wire=pass (m1_bos M5-close '
                'form +0.033R wire=FAIL)')
    description = ("M15 bb_reversion counter-bias setups, "
                   "entry at the M1 BOS close")
    context_description = (
        "M1 clock. Without threaded M5/M15/H4/D1 frames it "
        "produces nothing.")


class IfvgHierRetestPlaybook(IfvgHierM1Playbook):
    name = "ifvg_hier_retest"
    trigger_kind = "m1_bos_retest"
    measured = ('hierarchy m1_bos_retest entry-approach '
                '2026-12-15 +0.077R PF 1.127 n=60 halves '
                '+0.087/+0.067 wire=pass (m1_bos M5-close '
                'form +0.070R wire=FAIL)')
    description = ("M15 inversion-FVG setups inside D1+H4 "
                   "EMA200 bias, retest limit at the broken "
                   "M1 swing level")
    context_description = (
        "M5 clock. Without threaded M5/M15/H4/D1 frames it "
        "produces nothing.")


class HaBearishHaramiM15HierRetestPlaybook(
        HaBearishHaramiM15HierM1Playbook):
    name = "ha_bearish_harami_m15_hier_retest"
    trigger_kind = "m1_bos_retest"
    measured = ('hierarchy m1_bos_retest entry-approach '
                '2026-12-15 +0.134R PF 1.218 n=50 halves '
                '+0.077/+0.190 wire=pass (m1_bos M5-close '
                'form +0.058R wire=FAIL)')
    description = ("candleha:M15:bearish_harami setup in "
                   "multi-timeframe hierarchy sequence, "
                   "retest limit at the broken M1 swing level")
    context_description = (
        "M5 clock. Without threaded M5/M15/H4/D1 frames it "
        "produces nothing.")


class QmM5HierRetestPlaybook(QmM5HierM1Playbook):
    name = "qm_m5_hier_retest"
    trigger_kind = "m1_bos_retest"
    measured = ('hierarchy m1_bos_retest entry-approach '
                '2026-12-15 +0.049R PF 1.081 n=34 halves '
                '+0.074/+0.024 wire=pass (m1_bos M5-close '
                'form -0.148R wire=FAIL)')
    description = ("QM M5 setups inside D1+H4 EMA200 bias, "
                   "retest limit at the broken M1 swing level")
    context_description = (
        "M5 clock. Without threaded M5/H4/D1 frames it "
        "produces nothing.")
