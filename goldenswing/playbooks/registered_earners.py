"""Registered earners — measured producers wired live 2026-12-12.

Owner order (2026-12-12 07:00 MST): "When we are building we are
building everything to actually work. I'm not interested in keeping
anything for decorations."  The shapes that measured positive in
composition (never solo pass/fail theatre) are registered into the
live desk here, each producer running the EXACT measured pipeline
of its lane — definitions are imported, never redefined:

- ``breaker_seq`` / ``two_touch_seq``: conviction-sequenced
  triggers (sequence lane: breaker +0.170R n=70, two_touch
  +0.179R n=62, threshold 3.0, HTF bias, validity by conviction).
- ``mm_displacement``: market-maker pool sweep -> draw-on-liquidity
  bias -> displacement entry with structure+confirmation
  re-judgment (+0.390R PF 2.01 n=34, both halves positive).
- ``kijun_bounce``: H1 Kijun level bounce inside HTF SMA bias
  (+0.181R PF 1.34 n=91; Ichimoku's own bias score measured
  harmful and is NOT used).
- ``double_top``: H1 double-top neckline break (+0.385R PF 2.01
  n=20; double bottom measured negative and is NOT produced).
- ``sweep_reclaim_a``: sweep-reclaim strict A+-only (+0.085R
  n=212 both halves positive; B grade measured -0.23R and is
  never produced).
- ``rectangle_dn_bias`` / ``diamond_dn`` / ``abcd_loose_bias``:
  chart-pattern sheet earners (patterns lane: +0.610R PF 2.88
  n=30 / +0.228R PF 1.48 n=51 / +0.379R PF 1.84 n=18, all both
  halves positive; upside mirrors measured dead, never produced).
- Multi-TF pattern earners (patterns-mtf lane 2026-12-12, owner
  correction "the H1 bullshit"): patterns are TF-specific organs.
  M5 pennant/triple_top/bump_run_dn/triangle_break_dn, M15
  double_top/abcd_strict/triangle_break_dn/bump_run_dn/diamond_dn,
  H1 triangle_break_dn, H4 rectangle_dn (thin n=15) — each
  ``<pattern>_<tf>`` on its own clock, bias one TF up, exact
  measured pipeline (chart_patterns_mtf.earner_triggers_mtf).

``owner_shape`` (+0.091R) lives in owner_shape.py.  The MACD
momentum engine stays UNREGISTERED: measured -0.046R — registering
a losing engine is not "working", it is bleeding; its surface
stays, its orders never exist.

Internal/external structure (breadth lane) rides every candidate
as downside-filter EVIDENCE (external with the trade + internal
BOS against = the measured trap state -0.104R; fractal alignment
0/+4 = chasing) and as a census recorded-only family.  It is not
a hard gate: the measured cells were on other populations, and
gating would change the shapes that earned.

Live scan window: producers scan the last ``SCAN_BARS`` bars of
their clock (definitions unchanged inside the window; indices are
offset back to frame coordinates).  Without threaded frames a
producer returns [] — direction/structure cannot be measured,
never guessed.  One active trade at a time (the non-overlap shape
every lane measured).  Geometry floor legs ride the candidate;
refusal stays with the desk.
"""
from __future__ import annotations

import copy
import math
from types import MappingProxyType
from typing import ClassVar

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..frame_identity import frame_content_key
from ..golden.detector import GoldenSignal
from ..live.atr import atr_series
from .base import (
    Candidate,
    EngineContext,
    Playbook,
    _exact_bar_index,
    _exact_direction,
    _finite_number,
    _pin_ok_class,
    _plain_copy,
    sound_ohlc_frame,
    sound_spread,
)
from .chart_patterns import earner_triggers as pattern_triggers
from .chart_patterns_mtf import earner_triggers_mtf
from .market_maker import build_context, gen_pools, gen_triggers
from .owner_method import Trigger, simulate
from .owner_shape import SLEEVE_BASE_SCORE, floor_legs
from .sequence_composition import conviction_sequence_triggers, mm2_triggers
from .signal_sanity import (
    _pinned_machinery,
    clean_text,
    facts_keys_ok,
    frame_meta_ok,
    frame_scale_ok,
    geometry_fact_twins_ok,
    safe_echo,
    safe_error_text,
    scale_coherent,
    secret_free_facts,
    snapshot_signal,
)
from .strategy_breadth import chart_pattern_trades, ichimoku_trades, structure_states
from .sweep_reclaim import detect as sweep_detect
from .sweep_reclaim import simulate as sweep_simulate

SCAN_BARS = 1600
_TIMEOUT = 96


def _norm(df):
    """Frame with a real ``time`` column (runner frames carry a
    DatetimeIndex; lane pipelines read df["time"]).  Junk is
    absent (None), never a crash that leaves the previous
    threaded frames in place to trade stale."""
    if type(df) is not pd.DataFrame or len(df) == 0:
        return None
    cols = list(df.columns)
    if len(set(cols)) != len(cols):
        # Any duplicate column makes df[col] a DataFrame in the
        # lane pipelines (round7), not just OHLC/time.
        return None
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return None
    if not sound_ohlc_frame(df):
        return None
    try:
        if "time" in cols:
            if cols.count("time") != 1:
                return None
            if pd.api.types.is_datetime64_any_dtype(df["time"]):
                # Own the threaded frame: aliasing the caller's
                # frame let post-threading mutation (appended
                # future bars, rewritten closes) rewrite the
                # validated chart under the earner.
                out = df.copy(deep=True)
            elif pd.api.types.is_numeric_dtype(df["time"]) \
                    or pd.api.types.is_bool_dtype(df["time"]):
                # Epoch ints parse as nanoseconds since 1970:
                # a stale frame wearing a real frame's prices.
                return None
            else:
                out = df.copy()
                out["time"] = pd.to_datetime(
                    df["time"], utc=True, errors="raise")
            times = pd.DatetimeIndex(out["time"])
        elif isinstance(df.index, pd.DatetimeIndex):
            out = df.copy()
            out["time"] = pd.DatetimeIndex(df.index)
            times = pd.DatetimeIndex(df.index)
        else:
            return None
        # Strictly increasing or absent: unsorted/duplicate
        # time makes every asof/searchsorted bias read a
        # lookahead (or an ambiguous bar), never a signal.
        if times.hasnans or not times.is_monotonic_increasing \
                or times.has_duplicates:
            return None
        if isinstance(df.index, pd.DatetimeIndex) \
                and (times.tz is None) == (df.index.tz is None):
            # The time column and the index must name the same
            # bars: a stale column under fresh prices makes
            # every asof bias read the wrong era.
            left = times.tz_convert("UTC") if times.tz else times
            right = df.index.tz_convert("UTC") \
                if df.index.tz else df.index
            if not (left.asi8 == right.asi8).all():
                return None
        return out
    except (TypeError, ValueError, OverflowError):
        return None


def _setup_facts(context, signal, name):
    """(direction, entry, stop, target, evidence) or an error
    string.  Exact numbers only: NaN geometry passed every
    comparison below (risk<=0 and target-distance both False
    for NaN), string/bool direction fabricated a side, and a
    string context crashed the gate instead of refusing."""
    c = context if context is not None else getattr(
        signal, "live_context", None)
    if not isinstance(c, dict) or type(name) is not str:
        return None, "setup facts absent or unreadable"
    # Plain facts first (round14 evil-dict TOCTOU): a
    # dict/str subclass lies per read, and caller
    # mutation after the gate must not rewrite the
    # setup.  Judge one plain copy only.
    try:
        c = _plain_copy(c)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - duplicate keys refuse
        return None, "setup facts unreadable"
    if not secret_free_facts(c):
        return None, "setup facts carry a credential"
    if not facts_keys_ok(
            c, ("entry", "stop", "target", "direction", name)):
        return None, "setup facts carry respelled keys"
    if not geometry_fact_twins_ok(
            c, direction=_exact_direction(c.get("direction")),
            entry=_finite_number(c.get("entry")),
            invalidation=_finite_number(c.get("stop")),
            target=_finite_number(c.get("target"))):
        return None, "setup facts carry twin geometry"
    need = ("entry", "stop", "target", "direction", name)
    missing = [k for k in need if k not in c]
    if missing:
        return None, f"missing setup facts: {missing}"
    d = _exact_direction(c["direction"])
    if d == 0:
        return None, (f"direction must be +/-1, "
                      f"got {safe_echo(c['direction'])}")
    prices = [_finite_number(c[k])
              for k in ("entry", "stop", "target")]
    if any(v is None or v <= 1e-12 or v > 10 ** 7
           for v in prices):
        return None, "entry/stop/target must be positive numbers"
    # Epsilon/off-scale geometry: risk/target distances at
    # 1e-7 of a 3700 entry passed the exact-R check while
    # sizing divides by the epsilon (round7).
    if (prices[0] - prices[1]) * d <= prices[0] * 1e-9 \
            or (prices[0] - prices[1]) * d > prices[0] \
            or (prices[2] - prices[0]) * d <= prices[0] * 1e-9 \
            or (prices[2] - prices[0]) * d > prices[0]:
        return None, "entry/stop/target geometry degenerate"
    ev = c[name]
    if ev is None:
        ev = {}
    if not isinstance(ev, dict):
        return None, f"{name} evidence unreadable"
    # The signal itself must agree with the setup facts when
    # it carries them: a context for this earner stapled to a
    # signal pointing the other way / another playbook's kind /
    # a moved entry is an alias, not this setup.
    snap = snapshot_signal(signal) if signal is not None \
        else None
    if signal is not None and snap is None:
        return None, "signal answers differently per read"
    snap = snap or {}
    if signal is not None:
        # A PRESENT signal with empty/zero facts is not the
        # pinned facts-only contract (signal=None): stapling
        # sound context to a blank signal vouched for a trade
        # no producer emitted (census7a).
        if _exact_direction(snap.get("direction")) != d:
            return None, "signal direction disagrees with setup"
        sig_kind = snap.get("kind")
        if type(sig_kind) is not str or sig_kind != name:
            return None, f"signal kind {safe_echo(sig_kind)} != {safe_echo(name)}"
        for attr, want in (("entry_ref", prices[0]),
                           ("invalidation", prices[1])):
            got = _finite_number(snap.get(attr))
            if got is None or got <= 0 or abs(got - want) > \
                    1e-6 * max(1.0, abs(want)):
                return None, f"signal {attr} disagrees with setup"
        sig_targets = snap.get("targets")
        if type(sig_targets) not in (list, tuple) \
                or not sig_targets:
            return None, "signal target disagrees with setup"
        got = _finite_number(sig_targets[0])
        if got is None or abs(got - prices[2]) > \
                1e-6 * max(1.0, abs(prices[2])):
            return None, "signal target disagrees with setup"
    return (d, *prices, ev), ""


def _times(df) -> pd.DatetimeIndex:
    if isinstance(df.index, pd.DatetimeIndex):
        return df.index
    return pd.DatetimeIndex(pd.to_datetime(df["time"], utc=True))


_TF_MIN = MappingProxyType(
    {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240,
     "D1": 1440})
_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)


def _spacing_ok(tf, df) -> bool:
    """Median bar spacing is the labelled TF (round8): one
    aliased frame threaded into every slot voted as M5, H1,
    H4 and D1 agreement it never contained."""
    if type(tf) is not str or tf not in _TF_MIN \
            or type(df) is not pd.DataFrame or len(df) < 3 \
            or list(df.columns).count("time") != 1 \
            or not pd.api.types.is_datetime64_any_dtype(
                df["time"]):
        return False
    times = pd.DatetimeIndex(df["time"])
    if times.hasnans or times.has_duplicates \
            or not times.is_monotonic_increasing:
        return False
    diffs = np.diff(times.asi8) / 60e9
    want = float(_TF_MIN[tf])
    return bool(0.98 * want <= np.median(diffs) <= 1.02 * want
                and diffs.min() >= 0.5 * want)


def _gold_ctx_ok(ctx) -> bool:
    instrument = getattr(ctx, "instrument", None) \
        if ctx is not None else None
    return ctx is None or (
        type(instrument) is str
        and instrument in ("XAUUSD", "GC=F"))


# -- roster inner-candidate cache (perf19b) --------------------
# qm_m5_hier ran a fourth full QM base scan per M5 close on
# top of the hierarchy trio's three; the roster inner scan is
# a pure function of (roster class, ctx, threaded frames) for
# the live ctx shape, so an unchanged frame rescans for free.
# Key recomputed every call (in-place mutation misses),
# deepcopy stored and deepcopy returned on a hit (downstream
# mutates signal fields; the first caller gets the original
# list and cannot poison the store through it).  Bounded LRU.
_ROSTER_CACHE: dict = {}
_ROSTER_CACHE_MAX = 32


def _roster_cache_key(outer_cls, roster_cls, ctx, threaded):
    """Exact content key for the roster inner scan, or None
    to compute fresh.  Non-empty ctx.states are an inner
    input (fvg_midline reads them) and forecast/trap tables
    are unkeyed inputs — either present computes fresh, as
    does any unhashable/junk frame.  Threaded frames ride
    the key whole (auction's formation frame is threaded
    from _h1; the rest guard every other inner read)."""
    try:
        if not isinstance(roster_cls, type):
            return None
        states = ctx.states
        if type(states) not in (list, tuple) or len(states) \
                or ctx.forecast_table is not None \
                or ctx.trap_features is not None:
            return None
        instrument = ctx.instrument
        years = ctx.years
        balance = ctx.start_balance
        if type(instrument) is not str \
                or type(years) not in (int, float) \
                or type(balance) not in (int, float) \
                or not math.isfinite(years) \
                or not math.isfinite(balance):
            return None
        df_key = frame_content_key(ctx.df)
        if df_key is None:
            return None
        parts = []
        for tf, frame in threaded:
            if frame is None:
                parts.append((tf, None))
                continue
            if type(frame) is not pd.DataFrame:
                return None
            fk = frame_content_key(frame)
            if fk is None:
                return None
            parts.append((tf, fk))
        return (outer_cls, roster_cls, df_key, tuple(parts),
                instrument, float(years), float(balance))
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unhashable: fresh
        return None


def _roster_inner_cached(key, build):
    """Inner candidates via the cache: miss builds fresh
    (original list returned, deepcopy stored), hit returns a
    deepcopy of the store.  Junk inner shapes and uncopyable
    candidate graphs are never cached."""
    if key is None:
        return build()
    hit = _ROSTER_CACHE.get(key)
    if hit is not None:
        _ROSTER_CACHE[key] = _ROSTER_CACHE.pop(key)
        try:
            return copy.deepcopy(hit)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - store unreadable
            _ROSTER_CACHE.pop(key, None)
    inner = build()
    if type(inner) is list:
        try:
            stored = copy.deepcopy(inner)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - uncopyable: fresh
            return inner
        while len(_ROSTER_CACHE) >= _ROSTER_CACHE_MAX:
            _ROSTER_CACHE.pop(next(iter(_ROSTER_CACHE)))
        _ROSTER_CACHE[key] = stored
    return inner



# -- roster bias prep cache (perf20b) --------------------------
# _RosterHierBase._bias rebuilt spacing/sound scans and the
# prefix EMA200 for every inner candidate (QM inner lists run
# to hundreds).  Frame-only facts are prepped once per exact
# frame content and shared across candidates/earners/closes;
# mutation changes the content key and misses.  Bounded LRU.
_BIAS_CACHE: dict = {}
_BIAS_CACHE_MAX = 16
_NO_BIAS_PREP = object()


def _bias_prep(tf, frame_df):
    """(aware, end_ns, close, ema200, first_nonfinite) for a
    sound, correctly-spaced HTF frame, or None (no vote).
    Every guard the per-candidate _bias ran on the frame
    alone, once."""
    if type(tf) is not str or tf not in _TF_MIN \
            or type(frame_df) is not pd.DataFrame \
            or len(frame_df) == 0:
        return None
    key = frame_content_key(frame_df)
    cache_key = (tf, key) if key is not None else None
    if cache_key is not None:
        hit = _BIAS_CACHE.get(cache_key)
        if hit is not None:
            _BIAS_CACHE[cache_key] = _BIAS_CACHE.pop(cache_key)
            return None if hit is _NO_BIAS_PREP else hit
    if not _spacing_ok(tf, frame_df) \
            or not sound_ohlc_frame(frame_df):
        prep = None
    else:
        times = pd.DatetimeIndex(frame_df["time"])
        offset = _TF_MIN[tf] * 60_000_000_000
        asi8 = times.asi8
        if len(asi8) and int(asi8[-1]) \
                > np.iinfo(np.int64).max - offset:
            return None  # end-clock overflow: no prep, no vote
        close = frame_df["close"].to_numpy(float, copy=True)
        finite = np.isfinite(close)
        first_bad = int(np.argmax(~finite)) \
            if not finite.all() else len(close)
        prep = (times.tz is not None, asi8 + offset, close,
                pd.Series(close).ewm(
                    span=200, adjust=False).mean().to_numpy(),
                first_bad)
        # Frozen (round13): the prep is cached/shared, so
        # one caller's in-place edit poisoned every later
        # earner's bias vote.
        for arr in prep[1:4]:
            if isinstance(arr, np.ndarray):
                arr.setflags(write=False)
    if cache_key is not None:
        while len(_BIAS_CACHE) >= _BIAS_CACHE_MAX:
            _BIAS_CACHE.pop(next(iter(_BIAS_CACHE)))
        # None verdicts cache as a sentinel tuple shape the
        # caller distinguishes by identity check below.
        _BIAS_CACHE[cache_key] = prep if prep is not None \
            else _NO_BIAS_PREP
    return prep


class _EarnerBase(Playbook):
    live = True
    live_threshold = 0.0
    session_scope = "any"
    hunting_ground = HuntingGround()
    regime_scope = "both"
    target_r = 1.5
    measured = ""
    timeout = _TIMEOUT
    _scan_tf = ""

    def __init__(self, *, spread: float = 0.24) -> None:
        self.spread = sound_spread(spread)
        self._m1 = self._m5 = self._m15 = self._h1 = self._h4 = self._d1 = None

    def set_frames(self, m5_df=None, h1_df=None, h4_df=None,
                   d1_df=None, m15_df=None, m1_df=None) -> None:
        self._m5, self._h1 = _norm(m5_df), _norm(h1_df)
        self._h4, self._d1 = _norm(h4_df), _norm(d1_df)
        self._m15 = _norm(m15_df)
        self._m1 = _norm(m1_df)

    def _identity_ok(self) -> bool:
        # Instance-shadowed identity executes a different
        # measured shape under a registered (killable) name
        # the census never counted (census7a; hierarchy
        # earners already refuse this).
        for attr in ("name", "target_r", "timeout", "_scan_tf",
                     "measured", "trigger_kind", "variant",
                     "earner_key", "kind", "short_only",
                     "min_score", "roster_name", "_bias_attr"):
            if attr in self.__dict__:
                mine = self.__dict__[attr]
                theirs = getattr(type(self), attr, None)
                if type(mine) is not type(theirs) \
                        or mine != theirs:
                    return False
        # Class-level mutation after creation is the same
        # different measured shape (census8a).
        if not _pin_ok_class(type(self)):
            return False
        spread = getattr(self, "spread", None)
        if type(spread) not in _EXACT_NUMBERS:
            return False
        try:
            spread_f = float(spread)
        except (OverflowError, ValueError):
            return False
        # Measured vocabulary dress (round10): a junk/huge
        # target_r or timeout subclass crashed the scan or
        # minted a different exit shape under the name.
        target_r = _finite_number(
            getattr(self, "target_r", None))
        timeout = getattr(self, "timeout", None)
        return type(getattr(self, "name", None)) is str \
            and bool(self.name) \
            and math.isfinite(spread_f) \
            and 0 <= spread_f <= 100 \
            and target_r is not None \
            and 0 < target_r <= 100 \
            and type(timeout) is int \
            and 1 <= timeout <= 100000

    def _threaded_ok(self, frame) -> bool:
        """Frame-meta + scale coherence (round14): a
        foreign-scale threaded frame or meta naming a
        foreign symbol/clock must not vote beside the
        gold scan.  As-of the scan end, so a threaded
        frame running past a historical segment is
        judged at the segment's era."""
        try:
            anchor = float(frame["close"].iloc[-1])
            scan_end = pd.DatetimeIndex(frame["time"])[-1]
            if not frame_meta_ok(
                    frame,
                    self._scan_tf if type(self._scan_tf) is str
                    and self._scan_tf else None):
                return False
            threaded = {"M1": self._m1, "M5": self._m5,
                        "M15": self._m15, "H1": self._h1,
                        "H4": self._h4, "D1": self._d1}
            for tf, f in threaded.items():
                if f is None:
                    continue
                times = pd.DatetimeIndex(f["time"])
                at = int(times.searchsorted(
                    scan_end, side="right")) - 1
                if at < 0 or not frame_meta_ok(f, tf) \
                        or not scale_coherent(
                            anchor,
                            [float(f["close"].iloc[at])]):
                    return False
            return True
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - unreadable
            return False

    @property
    def frames_threaded(self) -> bool:
        try:
            return all(f is not None and len(f) for f in
                       (self._m5, self._h1, self._h4))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - forged frame absent
            return False

    # -- subclass hook: (frame, offset, [(Trigger, evidence), ...])
    def _triggers(self, frame):  # pragma: no cover - overridden
        raise NotImplementedError

    def _structure_evidence(self, m15, offset):
        """Internal/external downside-filter read per M15 bar."""
        if not self.frames_threaded:
            return None
        try:
            ext, internal, align = structure_states(
                m15, self._m5, self._h1, self._h4)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk frame absent, never crash
            return None
        return ext, internal, align

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        if not self._identity_ok():
            self.last_error = "instance identity shadowed"
            return []
        if ctx is None or not _gold_ctx_ok(ctx):
            # Generation, not only check_live_signal: earners
            # minted gold candidates on an EURUSD context and
            # only the later gate refused (round9).
            self.last_error = (
                "validated instrument is gold, got "
                f"{safe_echo(getattr(ctx, 'instrument', None))}")
            return []
        frame = _norm(ctx.df)
        if frame is None or len(frame) < 320:
            return []
        if not self.frames_threaded:
            return []
        if not self._threaded_ok(frame):
            self.last_error = "foreign-scale/meta threaded frame"
            return []
        offset = max(0, len(frame) - SCAN_BARS)
        scan = frame.iloc[offset:].reset_index(drop=True)
        if "time" not in scan.columns:
            scan = _norm(frame.iloc[offset:])
            scan = scan.reset_index(drop=True)
        try:
            # Pin judges/vocab (play15c): collector
            # rebinding them mid-scan restores before
            # the threaded/evidence re-judgement.
            import sys
            with _pinned_machinery(
                    sys.modules[__name__],
                    sys.modules[
                        "goldenswing.playbooks.signal_sanity"]):
                pairs = self._triggers(scan)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException as exc:  # noqa: BLE001 - journaled via last_error
            # Never silent: a swallowed defect reads as a dead
            # earner live (liveaudit 2026-12-12). Runner journals.
            self.last_error = safe_error_text(exc)
            return []
        # Callback rebinding (round14): the collector
        # flipped instrument/identity/threaded frames
        # mid-scan, after every entry gate passed.
        if not self._identity_ok() or not _gold_ctx_ok(ctx) \
                or not self._threaded_ok(frame):
            self.last_error = "collector rebound scan identity"
            return []
        # Every threaded frame present, and the scan frame,
        # must be its labelled TF (checked after trigger
        # collection so a collector defect still surfaces as
        # itself): aliased/mislabelled clocks faked HTF
        # agreement (round8).  Mixed naive/aware clocks
        # cannot be ordered against each other honestly.
        threaded = {"M1": self._m1, "M5": self._m5,
                    "M15": self._m15, "H1": self._h1,
                    "H4": self._h4, "D1": self._d1}
        bad_tf = [tf for tf, f in threaded.items()
                  if f is not None and not _spacing_ok(tf, f)]
        if type(self._scan_tf) is str and self._scan_tf \
                and not _spacing_ok(self._scan_tf, frame):
            bad_tf.append(self._scan_tf + "(scan)")
        aware = {pd.DatetimeIndex(f["time"]).tz is not None
                 for f in [frame, *threaded.values()]
                 if f is not None
                 and list(f.columns).count("time") == 1
                 and pd.api.types.is_datetime64_any_dtype(
                     f["time"])}
        if bad_tf or len(aware) > 1:
            self.last_error = (
                f"mislabelled frame spacing: {bad_tf}"
                if bad_tf else "mixed naive/aware frame clocks")
            return []
        times = _times(frame)
        atr = atr_series(frame["high"].to_numpy(float),
                         frame["low"].to_numpy(float),
                         frame["close"].to_numpy(float))
        struct = (self._structure_evidence(scan, offset)
                  if self._scan_tf == "M15" else None)
        out: list[Candidate] = []
        active_until = -1
        if type(pairs) not in (list, tuple) \
                or len(pairs) > 100000:
            self.last_error = "trigger producer returned no list"
            return []
        scan_median = float(np.median(
            frame["close"].to_numpy(float)))
        clean = []
        for pair in pairs:
            if type(pair) not in (list, tuple) or len(pair) != 2:
                continue
            trig, evidence = pair
            idx = _exact_bar_index(getattr(trig, "index", None))
            d = _exact_direction(getattr(trig, "direction", None))
            prices = [_finite_number(getattr(trig, k, None))
                      for k in ("entry", "stop", "target")]
            if idx is None or not 0 <= idx < len(scan) or d == 0 \
                    or any(v is None or v <= 0 or v > 10 ** 7
                           for v in prices) \
                    or (prices[0] - prices[1]) * d \
                    <= prices[0] * 1e-9 \
                    or (prices[0] - prices[1]) * d > prices[0] \
                    or (prices[2] - prices[0]) * d \
                    <= prices[0] * 1e-9 \
                    or (prices[2] - prices[0]) * d > prices[0] \
                    or not 0.5 * scan_median <= prices[0] \
                    <= 2.0 * scan_median \
                    or not isinstance(evidence, dict):
                continue
            # Plain facts only downstream, snapshot first
            # (round14): evidence answering clean on the
            # secret read and dissent/secret on the copy
            # read minted the dirty facts; a dissenting
            # geometry twin inside evidence is a second
            # trade; a credential-shaped trigger kind
            # leaked into factors.
            try:
                evidence_plain = _plain_copy(evidence)
                kind_plain = _plain_copy(
                    getattr(trig, "kind", ""))
                zone_plain = _plain_copy(
                    getattr(trig, "zone", None))
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S112
                continue
            if not secret_free_facts(evidence_plain) \
                    or not geometry_fact_twins_ok(
                        evidence_plain, direction=d,
                        entry=prices[0],
                        invalidation=prices[1],
                        target=prices[2]) \
                    or (type(kind_plain) is str
                        and kind_plain
                        and not clean_text(kind_plain)):
                continue
            clean.append((idx, d, prices, evidence_plain,
                          kind_plain, zone_plain))
        seen_trig = set()
        for idx, d, prices, evidence, kind, zone in sorted(
                clean, key=lambda p: p[0]):
            i = idx + offset
            key = (i, d, prices[0], prices[1], prices[2])
            if key in seen_trig or i <= active_until \
                    or i >= len(frame):
                continue
            seen_trig.add(key)
            full = Trigger(
                kind if type(kind) is str else self.name,
                i, d, prices[0], prices[1], prices[2], zone)
            _spread = self.spread
            sim = simulate(frame, full, spread=_spread,
                           timeout=self.timeout)
            if sim is None:
                if i != len(frame) - 1:
                    continue
                risk = abs(full.entry - full.stop)
                sim = {"r": -_spread / risk if risk > 0 else 0.0,
                       "exit": i, "why": "open"}
            if not isinstance(sim, dict):
                continue
            exit_raw = _exact_bar_index(sim.get("exit"))
            r_raw = _finite_number(sim.get("r"))
            if exit_raw is None \
                    or not i <= exit_raw < len(frame) \
                    or r_raw is None or abs(r_raw) > 1e6 \
                    or not clean_text(sim.get("why"), limit=128):
                # A junk why was dropped by the emission
                # filter AFTER active_until was set, blocking
                # every later honest trigger (round9).
                continue
            exit_idx, why = exit_raw, sim["why"]
            if (why == "timeout" and exit_idx == len(frame) - 1
                    and i + 1 + self.timeout > len(frame)):
                why = "open"
            active_until = exit_idx
            atr_raw = _finite_number(float(atr[i])) \
                if i < len(atr) else None
            atr_i = atr_raw if atr_raw is not None \
                and atr_raw > 0 else 0.0
            legs = floor_legs(full.entry, full.stop, full.target,
                              d, atr_i)
            ev = dict(evidence)
            ev["measured"] = self.measured
            if struct is not None and idx < len(struct[0]):
                ext, internal, align = (int(struct[0][idx]),
                                        int(struct[1][idx]),
                                        int(struct[2][idx]))
                ev["structure"] = {
                    "external": ext, "internal": internal,
                    "fractal_align": align,
                    "trap_counter_internal": bool(
                        ext == d and internal == -d),
                    "chasing_align": bool(align * d in (0, 4)),
                }
            context = {
                "entry": full.entry, "stop": full.stop,
                "target": full.target, "targets": [full.target],
                "direction": d, **legs,
                self.name: ev,
                "score": SLEEVE_BASE_SCORE,
                "score_kind": "sleeve_placeholder",
            }
            verdict = ("signal" if legs["floor_passed"]
                       else "rejected")
            context["assessment"] = {
                "verdict": verdict,
                "render": (
                    f"{verdict.upper()} {self.name} "
                    f"{'LONG' if d > 0 else 'SHORT'} @ "
                    f"{full.entry:.2f} stop {full.stop:.2f} "
                    f"target {full.target:.2f} "
                    f"({self.target_r:.1f}R) — {self.measured}"),
            }
            sig = GoldenSignal(
                index=i, timestamp=times[i], direction=d,
                score=SLEEVE_BASE_SCORE, kind=self.name,
                factors=[self.name,
                         ev.get("trigger", full.kind)
                         if clean_text(
                             ev.get("trigger", full.kind))
                         else self.name],
                entry_zone=(full.entry, full.entry),
                entry_ref=full.entry, invalidation=full.stop,
                targets=[full.target], atr=atr_i)
            # Independent copies: mutating the candidate's
            # context must not rewrite the signal's facts (or
            # the reverse) after emission.
            sig.live_context = _plain_copy(context)
            out.append(Candidate(
                playbook=self.name,
                outcome=Outcome(
                    signal=sig, entry_index=i, exit_index=exit_idx,
                    exit_reason=why, r_net=r_raw,
                    hold_bars=exit_idx - i,
                    # simulate charges self.spread/risk once;
                    # open fallback gross is 0.  Zero-risk
                    # fallback (r=0, no denominator) unstamped.
                    r_gross=(r_raw + float(_spread)
                             / abs(full.entry - full.stop)
                             if full.entry != full.stop
                             and _finite_number(_spread) is not None
                             and float(_spread) >= 0 else None),
                    r_risk_usd=(float(abs(full.entry - full.stop))
                                if full.entry != full.stop
                                and _finite_number(_spread)
                                is not None
                                and float(_spread) >= 0 else None),
                    precharged_spread_usd=(
                        float(_spread)
                        if full.entry != full.stop
                        and _finite_number(_spread) is not None
                        and float(_spread) >= 0 else None)),
                base_score=SLEEVE_BASE_SCORE,
                thesis=context["assessment"]["render"] + (
                    f"; exit {why} {r_raw:+.3f}R net"),
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        # Wrong-symbol context: earners are validated on gold
        # (XAUUSD, or the GC=F default their own live path
        # builds); EURUSD facts verify nothing here.  ctx=None
        # stays the pinned facts-only contract (round7).
        if not self._identity_ok():
            return False, "instance identity shadowed"
        if not _gold_ctx_ok(ctx):
            return False, (
                "validated universe is gold, got "
                f"{safe_echo(getattr(ctx, 'instrument', None))}")
        facts, err = _setup_facts(context, signal, self.name)
        if facts is None:
            return False, err
        d, entry, stop, target, ev = facts
        risk = (entry - stop) * d
        if risk <= 0:
            return False, f"stop on the wrong side (risk {risk:.4f})"
        ctx_df = getattr(ctx, "df", None) \
            if ctx is not None else None
        if signal is not None and ctx_df is not None \
                and not frame_scale_ok(entry, ctx_df,
                               index=getattr(signal, "index", None)):
            return False, "entry off the chart scale"
        target_r = _finite_number(self.target_r)
        if target_r is None or target_r <= 0:
            return False, "declared target_r unreadable"
        if abs((target - entry) * d
               - target_r * risk) > 1e-6 * risk:
            return False, (
                f"target distance {(target - entry) * d:.4f} != "
                f"{target_r}R — the measured shape")
        return self._check_evidence(ev, d)

    def _check_evidence(self, ev: dict, d: int) -> tuple[bool, str]:
        return True, ""

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or type(t) is not int \
                or not sound_ohlc_frame(df) \
                or t < 0 or t >= len(df):
            return []
        sub = df.iloc[:t + 1]
        ctx = EngineContext(df=sub, states=[], years=0.0)
        return [cand.outcome.signal
                for cand in self.candidates(ctx)
                if cand.signal_index == t]


class _ConvictionSeqBase(_EarnerBase):
    _scan_tf = "M15"
    trigger_kind = ""

    def _triggers(self, scan):
        ctx = build_context(scan, self._m5, self._h1, self._h4)
        raw = [t for t in gen_triggers(scan)
               if t.kind == self.trigger_kind]
        seq, _funnel, journal = conviction_sequence_triggers(
            scan, ctx, raw, threshold=3.0)
        # Keyed by (bar, direction): two opposite triggers
        # completing on one bar must not cross-attribute
        # conviction evidence (round9).
        entered = {(j["entry_bar"], j["dir"]): j
                   for j in journal
                   if j["outcome"] == "entered"}
        pairs = []
        for trig in seq:
            j = entered.get((trig.index, trig.direction), {})
            pairs.append((trig, {
                "trigger": self.trigger_kind,
                "trigger_bar_offset": (trig.index
                                       - j.get("trigger_bar",
                                               trig.index)),
                "conviction": j.get("conviction"),
                "evidence": [[int(b), str(n), float(w)]
                             for b, n, w in j.get("evidence", [])],
            }))
        return pairs

    def _check_evidence(self, ev, d):
        if ev.get("trigger") != self.trigger_kind:
            return False, (f"trigger {safe_echo(ev.get('trigger'))} != "
                           f"{safe_echo(self.trigger_kind)}")
        conv = _finite_number(ev.get("conviction"))
        if conv is None or conv < 3.0:
            return False, (f"conviction {conv} below advance "
                           f"threshold 3.0 — scanner regression")
        return True, ""


class BreakerSeqPlaybook(_ConvictionSeqBase):
    name = "breaker_seq"
    trigger_kind = "breaker"
    measured = "conviction-seq +0.170R n=70 (sequence lane)"
    description = ("Breaker block trigger sequenced: HTF bias, "
                   "arrival, M5 structure + confirmation in either "
                   "order, conviction re-judged every bar, entry "
                   "on advance at conviction >= 3")
    context_description = (
        "M15 entries, any session. Fires only where a breaker "
        "trigger completes its sequence with conviction >= 3; "
        "without threaded M5/H1/H4 frames it produces nothing.")


class TwoTouchSeqPlaybook(_ConvictionSeqBase):
    name = "two_touch_seq"
    trigger_kind = "two_touch"
    measured = "conviction-seq +0.179R n=62 (sequence lane)"
    description = ("Two-touch liquidity fade trigger sequenced "
                   "with conviction re-judgment, entry on advance "
                   "at conviction >= 3")
    context_description = (
        "M15 entries, any session. Fires only where a two-touch "
        "trigger completes its sequence with conviction >= 3; "
        "without threaded M5/H1/H4 frames it produces nothing.")


class MMDisplacementPlaybook(_EarnerBase):
    name = "mm_displacement"
    _scan_tf = "M15"
    measured = "+0.390R PF 2.01 n=34 both halves + (sequence lane)"
    description = ("Market-maker model: liquidity pool swept, "
                   "draw-on-liquidity bias, displacement entry "
                   "after structure+confirmation re-judgment; "
                   "retest is the add, never the entry")
    context_description = (
        "M15 entries, any session. Needs threaded M5/H1/H4/D1 "
        "frames (pools read D1); without them it produces "
        "nothing — never guessed.")

    def _identity_ok(self) -> bool:
        # Same measured-identity gate as _EarnerBase; the
        # duplicated copy missed vocabulary/spread-overflow
        # hardening (round10).
        return super()._identity_ok()

    @property
    def frames_threaded(self) -> bool:
        return super().frames_threaded and self._d1 is not None \
            and len(self._d1) > 0

    def _triggers(self, scan):
        ctx = build_context(scan, self._m5, self._h1, self._h4)
        pools = gen_pools(scan, self._d1)
        trigs, funnel = mm2_triggers(scan, ctx, pools,
                                     entry_mode="displacement")
        return [(t, {"trigger": "mm2_displacement",
                     "funnel": {k: int(v) for k, v in funnel.items()}})
                for t in trigs]

    def _check_evidence(self, ev, d):
        if ev.get("trigger") != "mm2_displacement":
            return False, ("not a displacement entry — retest entry "
                           "measured negative, never produced")
        return True, ""


class KijunBouncePlaybook(_EarnerBase):
    name = "kijun_bounce"
    _scan_tf = "M15"
    measured = "+0.181R PF 1.34 n=91 both halves + (breadth lane)"
    description = ("H1 Kijun line as a level inside HTF SMA bias: "
                   "M15 touch + reclaim + confirmation candle; "
                   "Ichimoku bias score measured harmful, unused")
    context_description = (
        "M15 entries, any session. Fires only inside HTF SMA "
        "bias; without threaded M5/H1/H4 frames it produces "
        "nothing.")

    def _triggers(self, scan):
        trades = ichimoku_trades(scan, self._h1, self._h4)[
            "kijun_bounce_smagate"]
        close = scan["close"].to_numpy(float)
        pairs = []
        for i, d, stop, pat in trades:
            entry = float(close[i])
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            pairs.append((Trigger("kijun_bounce", int(i), int(d),
                                  entry, float(stop),
                                  entry + d * 1.5 * risk),
                          {"trigger": "kijun_bounce",
                           "pattern": str(pat),
                           "bias": "htf_sma"}))
        return pairs


class DoubleTopPlaybook(_EarnerBase):
    name = "double_top"
    _scan_tf = "H1"
    measured = "+0.385R PF 2.01 n=20 both halves + (breadth lane)"
    description = ("H1 double top: two swing highs within "
                   "0.25ATR, neckline break close, stop beyond "
                   "the highs; double bottom measured negative, "
                   "never produced")
    context_description = (
        "H1 entries, any session, short only by construction. "
        "Without threaded frames it produces nothing.")

    def _triggers(self, scan):
        trades = chart_pattern_trades(scan, self._h4).get(
            "double_top", [])
        close = scan["close"].to_numpy(float)
        pairs = []
        for i, d, stop, _tag in trades:
            entry = float(close[i])
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            pairs.append((Trigger("double_top", int(i), int(d),
                                  entry, float(stop),
                                  entry + d * 1.5 * risk),
                          {"trigger": "double_top"}))
        return pairs

    def _check_evidence(self, ev, d):
        if d != -1:
            return False, "double_top is short-only by construction"
        return True, ""


class SweepReclaimAPlaybook(_EarnerBase):
    name = "sweep_reclaim_a"
    _scan_tf = "M15"
    target_r = 2.0
    measured = "strict A+-only +0.085R n=212 both halves + "\
               "(mining lane)"
    description = ("Sweep reclaim strict A+-only: level swept "
                   "0.05-0.80ATR, reclaim close with force, "
                   "chart+H1 EMA200 bias, score >= 80, 2ATR stop, "
                   "2R target; B grade measured -0.23R, never "
                   "produced")
    context_description = (
        "M15 entries, any session. Fires only on A+ grade with "
        "bias; without threaded frames it produces nothing.")

    def _triggers(self, scan):
        pairs = []
        for sig in sweep_detect(scan, self._h1, min_score=80.0):
            if sig.grade != "A+":
                continue
            trig = Trigger("sweep_reclaim_a", sig.index,
                           sig.direction, sig.entry, sig.stop,
                           sig.target,
                           (min(sig.level, sig.extreme),
                            max(sig.level, sig.extreme)))
            pairs.append((trig, {
                "trigger": "sweep_reclaim",
                "grade": sig.grade, "score": round(sig.score, 2),
                "level": sig.level, "extreme": sig.extreme,
                "components": {k: round(float(v), 2)
                               for k, v in sig.components.items()},
            }))
        return pairs

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        # Measured exit machinery is the sweep simulate (64-bar
        # hold), not the unified 96 — r_net must stay the lane's.
        out = super().candidates(ctx)
        frame = _norm(ctx.df)
        if frame is None:
            return out
        for cand in out:
            ev = cand.context[self.name]
            from .sweep_reclaim import ReclaimSignal
            sig = ReclaimSignal(
                index=cand.signal_index, direction=cand.direction,
                entry=cand.context["entry"],
                stop=cand.context["stop"],
                target=cand.context["target"],
                level=ev.get("level", cand.context["entry"]),
                extreme=ev.get("extreme", cand.context["stop"]),
                score=ev.get("score", 80.0), grade="A+",
                components=ev.get("components", {}))
            if cand.outcome.exit_reason != "open":
                _spread = self.spread
                r_sweep = _finite_number(sweep_simulate(
                    frame, sig, spread=_spread))
                if r_sweep is not None and abs(r_sweep) <= 1e6:
                    cand.outcome.r_net = r_sweep
                    _risk = abs(cand.context["entry"]
                                - cand.context["stop"])
                    if r_sweep != 0.0 and _risk > 0 \
                            and _finite_number(_spread) is not None \
                            and float(_spread) >= 0:
                        cand.outcome.r_gross = (
                            r_sweep + float(_spread) / _risk)
                        cand.outcome.r_risk_usd = float(_risk)
                        cand.outcome.precharged_spread_usd = \
                            float(_spread)
                    else:
                        # 0.0 is also sweep_simulate's forged-
                        # input return: never stamp it.
                        cand.outcome.r_gross = None
                        cand.outcome.r_risk_usd = None
                        cand.outcome.precharged_spread_usd = None
        return out

    def _check_evidence(self, ev, d):
        if ev.get("grade") != "A+":
            return False, (f"grade {safe_echo(ev.get('grade'))} != A+ — "
                           f"strict A+-only is the measured shape")
        return True, ""


class _ChartPatternBase(_EarnerBase):
    """Chart-pattern sheet earner: exact measured pipeline
    (chart_patterns.earner_triggers, H1, 1.5R, 48-bar timeout)."""
    _scan_tf = "H1"
    timeout = 48
    earner_key = ""
    variant = ""
    short_only = False

    def _triggers(self, scan):
        return pattern_triggers(self.earner_key, scan, self._h4)

    def _check_evidence(self, ev, d):
        if ev.get("variant") != self.variant:
            return False, (f"variant {safe_echo(ev.get('variant'))} != "
                           f"{safe_echo(self.variant)} — the measured shape")
        if self.short_only and d != -1:
            return False, (f"{self.name} is short-only by "
                           f"construction; upside mirror measured "
                           f"dead, never produced")
        return True, ""


class RectangleDnBiasPlaybook(_ChartPatternBase):
    name = "rectangle_dn_bias"
    earner_key = "rectangle_dn"
    variant = "rectangle_dn_bias"
    short_only = True
    measured = "+0.610R PF 2.88 n=30 both halves + (patterns lane)"
    description = ("H1 rectangle breakdown short inside H4 SMA "
                   "down-bias: flat range, breakout close below "
                   "the band, stop at range mid; rectangle-up "
                   "measured weak, never produced")
    context_description = (
        "H1 entries, any session, short only by construction. "
        "Without threaded frames it produces nothing.")


class DiamondDnPlaybook(_ChartPatternBase):
    name = "diamond_dn"
    earner_key = "diamond_dn"
    variant = "diamond_dn"
    short_only = True
    measured = "+0.228R PF 1.48 n=51 both halves + (patterns lane)"
    description = ("H1 diamond breakdown short: width expands "
                   "then contracts, breakout close below the "
                   "contracting boundary, ungated (bias variant "
                   "measured worse); diamond-up dead, never "
                   "produced")
    context_description = (
        "H1 entries, any session, short only by construction. "
        "Without threaded frames it produces nothing.")


class AbcdLooseBiasPlaybook(_ChartPatternBase):
    name = "abcd_loose_bias"
    earner_key = "abcd_loose"
    variant = "abcd_loose_bias"
    measured = ("+0.379R PF 1.84 n=18 both halves + "
                "(patterns lane; thin sample caveat)")
    description = ("ABCD harmonic, loose ratio tolerance, D-zone "
                   "confirmation candle while the D extreme "
                   "holds, inside H4 SMA bias; strict precision "
                   "measured worse, unused")
    context_description = (
        "H1 entries, any session. Fires only on D-zone "
        "confirmation inside H4 bias; without threaded frames "
        "it produces nothing.")


class _MtfPatternBase(_EarnerBase):
    """Multi-TF chart-pattern earner: exact measured pipeline
    (chart_patterns_mtf.earner_triggers_mtf, 1.5R, 48-bar
    timeout of the pattern TF, bias one TF up)."""
    timeout = 48
    earner_key = ""
    variant = ""
    short_only = False
    # Immutable: mutating the shared dict rewired every MTF
    # earner's bias clock at once (round7).
    _bias_attr: ClassVar = __import__("types").MappingProxyType(
        {"M5": "_m15", "M15": "_h1", "H1": "_h4", "H4": "_d1"})

    def _identity_ok(self) -> bool:
        # Same measured-identity gate as _EarnerBase; the
        # duplicated copy missed vocabulary/spread-overflow
        # hardening (round10).
        return super()._identity_ok()

    @property
    def frames_threaded(self) -> bool:
        attr = self._bias_attr.get(self._scan_tf)
        bias = getattr(self, attr, None) if attr else None
        return bias is not None and len(bias) > 0

    def _triggers(self, scan):
        bias = getattr(self, self._bias_attr[self._scan_tf])
        return earner_triggers_mtf(self.earner_key, self._scan_tf,
                                   scan, bias)

    def _check_evidence(self, ev, d):
        if ev.get("variant") != self.variant:
            return False, (f"variant {safe_echo(ev.get('variant'))} != "
                           f"{safe_echo(self.variant)} — the measured shape")
        if ev.get("tf") != self._scan_tf:
            return False, (f"tf {safe_echo(ev.get('tf'))} != "
                           f"{safe_echo(self._scan_tf)} — pattern x TF shape")
        if self.short_only and d != -1:
            return False, (f"{self.name} is short-only by "
                           f"construction; upside mirror measured "
                           f"dead, never produced")
        return True, ""


def _mtf_class(name, key, tf, variant, measured, description,
               short_only=False):
    import re as _re
    if type(name) is not str or not _re.fullmatch(
            r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", name) \
            or type(key) is not str or not _re.fullmatch(
                r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", key) \
            or type(tf) is not str or tf not in (
                "M5", "M15", "H1", "H4") \
            or type(variant) is not str or not _re.fullmatch(
                r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", variant) \
            or type(measured) is not str or not measured \
            or type(description) is not str or not description \
            or type(short_only) is not bool:
        raise ValueError("junk MTF earner declaration")
    return type(
        "".join(w.capitalize() for w in name.split("_"))
        + "Playbook",
        (_MtfPatternBase,),
        {"name": name, "earner_key": key, "_scan_tf": tf,
         "variant": variant, "short_only": short_only,
         "measured": measured, "description": description,
         "context_description": (
             f"{tf} entries, any session"
             + (", short only by construction" if short_only
                else "")
             + ". Bias one TF up; without threaded frames it "
               "produces nothing.")})


PennantM5Playbook = _mtf_class(
    "pennant_m5", "pennant", "M5", "pennant",
    "+0.133R PF 1.25 n=152 both halves + (patterns-mtf lane)",
    "M5 pennant continuation: converging post-pole range, "
    "breakout close in pole direction; earns M5 only, bias "
    "variant measured worse, ungated")
TripleTopM5Playbook = _mtf_class(
    "triple_top_m5", "triple_top", "M5", "triple_top",
    "+0.202R PF 1.42 n=39 both halves + (patterns-mtf lane)",
    "M5 triple top: three swing highs, neckline break close, "
    "stop beyond the highs; triple bottom measured catastrophic, "
    "never produced", short_only=True)
BumpRunDnM5Playbook = _mtf_class(
    "bump_run_dn_m5", "bump_run_dn", "M5", "bump_run_dn_bias",
    "+0.106R PF 1.20 n=79 both halves + (patterns-mtf lane)",
    "M5 bump-and-run breakdown short inside M15 SMA down-bias; "
    "bump_run_up measured dead, never produced",
    short_only=True)
TriangleBreakDnM5Playbook = _mtf_class(
    "triangle_break_dn_m5", "triangle_break_dn", "M5",
    "triangle_break_dn_bias",
    "+0.084R PF 1.15 n=296 both halves + (patterns-mtf lane)",
    "M5 triangle breakdown short inside M15 SMA down-bias; "
    "upside break measured dead on M5, never produced",
    short_only=True)
DoubleTopM15Playbook = _mtf_class(
    "double_top_m15", "double_top", "M15", "double_top_bias",
    "+0.380R PF 1.92 n=45 both halves + (patterns-mtf lane)",
    "M15 double top neckline break short inside H1 SMA "
    "down-bias; double bottom dead on every TF, never produced",
    short_only=True)
AbcdStrictM15Playbook = _mtf_class(
    "abcd_strict_m15", "abcd_strict", "M15", "abcd_strict_bias",
    "+0.246R PF 1.50 n=60 both halves + (patterns-mtf lane)",
    "M15 ABCD harmonic strict tolerance, D-zone confirmation "
    "inside H1 SMA bias; ABCD earns M15/H1 with bias only")
TriangleBreakDnM15Playbook = _mtf_class(
    "triangle_break_dn_m15", "triangle_break_dn", "M15",
    "triangle_break_dn",
    "+0.109R PF 1.20 n=203 halves +0.109/+0.109 "
    "(patterns-mtf lane)",
    "M15 triangle breakdown short, ungated; upside break "
    "measured dead, never produced", short_only=True)
BumpRunDnM15Playbook = _mtf_class(
    "bump_run_dn_m15", "bump_run_dn", "M15", "bump_run_dn",
    "+0.130R PF 1.25 n=86 both halves + (patterns-mtf lane)",
    "M15 bump-and-run breakdown short, ungated; bump_run_up "
    "measured dead, never produced", short_only=True)
DiamondDnM15Playbook = _mtf_class(
    "diamond_dn_m15", "diamond_dn", "M15", "diamond_dn_bias",
    "+0.081R PF 1.14 n=89 both halves + (patterns-mtf lane)",
    "M15 diamond breakdown short inside H1 SMA down-bias; "
    "diamond-up dead, never produced", short_only=True)
TriangleBreakDnH1Playbook = _mtf_class(
    "triangle_break_dn_h1", "triangle_break_dn", "H1",
    "triangle_break_dn",
    "+0.146R PF 1.27 n=53 both halves + (patterns-mtf lane)",
    "H1 triangle breakdown short, ungated; upside break "
    "measured dead, never produced", short_only=True)
RectangleDnH4Playbook = _mtf_class(
    "rectangle_dn_h4", "rectangle_dn", "H4", "rectangle_dn",
    "+0.392R PF 1.97 n=15 both halves + (patterns-mtf lane; "
    "thin sample caveat)",
    "H4 rectangle breakdown short, ungated (H4 bias halves not "
    "comparable, verdict rests on ungated); rectangle-up "
    "measured weak, never produced", short_only=True)
class _ObMidpointBase(_EarnerBase):
    """OB/breaker midpoint limit, validity score >= 4 of 7.

    Exact measured pipeline (ob_definitions lane + liquidity
    target variant measured at registration): formation ->
    return to zone -> midpoint limit fill, stop beyond extreme
    +0.25 ATR, target = max(2R, next confirmed liquidity pool)
    (pure-liquidity target measured worse; liquidity_max improved
    3 of 4 shapes, identical on the 4th), score>=4 improves
    expectancy on all four shapes vs ungated.  Placebo honesty
    from the lane record: mechanism is displacement direction +
    deep midpoint geometry, not zone magic.
    """
    target_r = 2.0
    timeout = 400
    kind = ""
    min_score = 4

    def _triggers(self, scan):
        from .ob_definitions import (
            _bias_at,
            breaker_setups,
            evaluate,
            find_setups,
            htf_bias_series,
        )
        htf = self._h1 if self._scan_tf == "M15" else self._h4
        # Strictness lane 2026-12-12: displacement gate starved
        # OB (loose score>=4 doubles total R, expectancy holds);
        # breaker measured worse loose, keeps the gate.
        obs = find_setups(scan, htf,
                          displacement_gate=self.kind != "ob")
        if self.kind == "breaker":
            setups = breaker_setups(scan, obs)
            times, bias = htf_bias_series(htf)
            scan_times = scan["time"].to_numpy()
            for b in setups:
                b["evidence"]["htf_align"] = int(
                    _bias_at(times, bias, scan_times[b["formed"]])
                    == b["direction"])
        else:
            setups = obs
        trades = evaluate(scan, setups, entry_mode="midpoint",
                          target_mode="liquidity_max")
        self._ob_setups = {t["bar"]: t["setup"] for t in trades
                           if t["score"] >= self.min_score}
        pairs = []
        for t in trades:
            if t["score"] < self.min_score:
                continue
            pairs.append((Trigger(
                self.name, int(t["bar"]), int(t["direction"]),
                float(t["entry"]), float(t["stop"]),
                float(t["target"]),
                (float(t["zone"][0]), float(t["zone"][1]))),
                {"trigger": f"{self.kind}_midpoint",
                 "score": int(t["score"]),
                 "criteria": {k: int(v) for k, v
                              in t["evidence"].items()},
                 "touch": int(t["touch"]),
                 "zone": [float(t["zone"][0]),
                          float(t["zone"][1])],
                 "target_mode": "liquidity_max"}))
        return pairs

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        # r_net from the exact measured simulate (entry bar can
        # stop out; 400-bar horizon), not the unified next-bar one.
        out = super().candidates(ctx)
        frame = _norm(ctx.df)
        if frame is None:
            return out
        offset = max(0, len(frame) - SCAN_BARS)
        from .ob_definitions import simulate_setup
        for cand in out:
            if cand.outcome.exit_reason == "open":
                continue
            setup = dict(getattr(self, "_ob_setups", {}).get(
                cand.signal_index - offset) or {})
            if not setup:
                continue
            try:
                setup["formed"] = int(setup["formed"]) + offset
                setup["ob_bar"] = int(setup["ob_bar"]) + offset
                res = simulate_setup(
                    frame, setup, entry_mode="midpoint",
                    target_mode="liquidity_max")
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException as exc:  # noqa: BLE001 - one junk
                # setup never kills the earner's other candidates
                self.last_error = safe_error_text(exc)
                continue
            if res and _finite_number(res.get("r")) is not None \
                    and abs(float(res["r"])) <= 1e6 \
                    and isinstance(res.get("exit_bar"), int) \
                    and not isinstance(res.get("exit_bar"), bool) \
                    and cand.signal_index <= res["exit_bar"] \
                    < len(frame):
                cand.outcome.r_net = float(res["r"])
                _risk = _finite_number(res.get("risk"))
                _spread = _finite_number(res.get("spread"))
                if _risk is not None and _risk > 0 \
                        and _spread is not None and _spread >= 0:
                    cand.outcome.r_gross = (
                        float(res["r"]) + _spread / _risk)
                    cand.outcome.r_risk_usd = float(_risk)
                    cand.outcome.precharged_spread_usd = \
                        float(_spread)
                else:
                    cand.outcome.r_gross = None
                    cand.outcome.r_risk_usd = None
                    cand.outcome.precharged_spread_usd = None
                cand.outcome.exit_index = int(res["exit_bar"])
                cand.outcome.hold_bars = (
                    cand.outcome.exit_index - cand.signal_index)
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        if not self._identity_ok():
            return False, "instance identity shadowed"
        if not _gold_ctx_ok(ctx):
            return False, "validated universe is gold"
        facts, err = _setup_facts(context, signal, self.name)
        if facts is None:
            return False, err
        d, entry, stop, target, ev = facts
        risk = (entry - stop) * d
        if risk <= 0:
            return False, f"stop on the wrong side (risk {risk:.4f})"
        ctx_df = getattr(ctx, "df", None) \
            if ctx is not None else None
        if signal is not None and ctx_df is not None \
                and not frame_scale_ok(entry, ctx_df,
                               index=getattr(signal, "index", None)):
            return False, "entry off the chart scale"
        if (target - entry) * d < 2.0 * risk - 1e-6 * risk:
            return False, (
                f"target distance {(target - entry) * d:.4f} below "
                f"2R minimum — liquidity_max measured shape")
        return self._check_evidence(ev, d)

    def _check_evidence(self, ev, d):
        if ev.get("trigger") != f"{self.kind}_midpoint":
            return False, (f"trigger {safe_echo(ev.get('trigger'))} != "
                           f"{self.kind}_midpoint")
        score = _finite_number(ev.get("score"))
        if score is None or score < self.min_score:
            return False, (f"validity score {ev.get('score')} below "
                           f"{self.min_score} — measured shape")
        return True, ""


class ObMidpointM15Playbook(_ObMidpointBase):
    name = "ob_midpoint_m15"
    _scan_tf = "M15"
    kind = "ob"
    measured = ("midpoint score>=4 liquidity_max +0.569R PF 2.15 "
                "n=178 both halves + (ob-definitions lane; "
                "ungated +0.481 n=313)")
    description = ("M15 order block midpoint limit: displacement "
                   "close beyond swing, return to zone, limit at "
                   "50%, validity score >= 4 of 7, stop beyond "
                   "extreme +0.25ATR, target max(2R, next "
                   "liquidity pool)")
    context_description = (
        "M15 entries, any session. Needs threaded H1 frame for "
        "HTF alignment evidence; without frames it produces "
        "nothing.")


class ObMidpointH1Playbook(_ObMidpointBase):
    name = "ob_midpoint_h1"
    _scan_tf = "H1"
    kind = "ob"
    measured = ("midpoint score>=4 liquidity_max +0.967R PF 3.73 "
                "n=46 both halves + (ob-definitions lane; "
                "ungated +0.865 n=78)")
    description = ("H1 order block midpoint limit, validity "
                   "score >= 4 of 7, stop beyond extreme "
                   "+0.25ATR, target max(2R, next liquidity pool)")
    context_description = (
        "H1 entries, any session. Needs threaded H4 frame for "
        "HTF alignment evidence; without frames it produces "
        "nothing.")


class BreakerMidpointM15Playbook(_ObMidpointBase):
    name = "breaker_midpoint_m15"
    _scan_tf = "M15"
    kind = "breaker"
    measured = ("midpoint score>=4 liquidity_max +0.576R PF 2.19 "
                "n=243 both halves + (ob-definitions lane; "
                "ungated +0.467 n=417)")
    description = ("M15 breaker midpoint limit: failed OB flipped "
                   "by MSS close, retrace to zone midpoint, "
                   "validity score >= 4 of 7, target max(2R, "
                   "next liquidity pool)")
    context_description = (
        "M15 entries, any session. Needs threaded H1 frame; "
        "without frames it produces nothing.")


class BreakerMidpointH1Playbook(_ObMidpointBase):
    name = "breaker_midpoint_h1"
    _scan_tf = "H1"
    kind = "breaker"
    measured = ("midpoint score>=4 liquidity_max +0.310R PF 1.55 "
                "n=70 both halves + (ob-definitions lane; "
                "ungated +0.286 n=115)")
    description = ("H1 breaker midpoint limit, validity score "
                   ">= 4 of 7, target max(2R, next liquidity "
                   "pool)")
    context_description = (
        "H1 entries, any session. Needs threaded H4 frame; "
        "without frames it produces nothing.")


class _RosterHierBase(_EarnerBase):
    """Roster playbook composed with D1+H4 EMA200 hierarchy bias
    (roster lane 2026-12-12, scripts/roster_hier_variants.py,
    predeclared): the roster producer runs unchanged; only
    candidates whose direction agrees with BOTH HTF EMA200 biases
    at the signal bar (causal asof) are produced.  Without threaded
    D1/H4 frames it produces nothing — bias never guessed."""

    _scan_tf = "H1"
    roster_cls = None
    roster_name = ""

    def _triggers(self, frame):  # pragma: no cover - overridden path
        return []

    def _bias(self, frame_df, when, direction, tf=None,
              _prep=_NO_BIAS_PREP) -> bool:
        """EMA200 bias of the last HTF bar CLOSED by ``when``.

        Round8: sign.asof(when) on bar-OPEN times read the
        forming HTF bar's close (future knowledge), voted
        forever after a dead feed, and voted before EMA200
        warmup.  Closed, fresh (TF + long weekend), warmed
        (>= 200 bars), spacing actually ``tf``, same clock
        awareness — or no vote.

        perf20b: frame-only facts (spacing/sound verdicts,
        bar-end clock, closes, EMA200 series) come from a
        content-keyed prep — the per-candidate form rebuilt
        the prefix EMA and re-ran spacing/sound scans for
        every inner candidate.  EMA200 adjust=False is a
        causal recursion, so the full-series value at i is
        bit-identical to the prefix computation's last
        value; freshness is the same bound in integer ns.
        """
        d = _exact_direction(direction)
        if d == 0 or type(tf) is not str or tf not in _TF_MIN \
                or type(when) is not pd.Timestamp \
                or pd.isna(when):
            return False
        prep = _bias_prep(tf, frame_df) \
            if _prep is _NO_BIAS_PREP else _prep
        if prep is None:
            return False
        aware, end_ns, close, ema, first_bad = prep
        if aware == (when.tzinfo is None):
            return False
        i = int(np.searchsorted(
            end_ns, when.value, side="right")) - 1
        if i < 200 or i >= first_bad:
            return False
        age_ns = when.value - int(end_ns[i])
        if not 0 <= age_ns <= (_TF_MIN[tf] + 96 * 60) \
                * 60_000_000_000:
            return False
        return bool(np.isfinite(ema[i])
                    and (close[i] - ema[i]) * d > 0)

    def _thread_inner(self, pb) -> None:
        """Family producers need their formation frame threaded
        exactly as the runner's scheduled scan threads it;
        roster producers need nothing."""

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        if not self._identity_ok():
            self.last_error = "instance identity shadowed"
            return []
        if ctx is None or not _gold_ctx_ok(ctx):
            self.last_error = (
                "validated instrument is gold, got "
                f"{safe_echo(getattr(ctx, 'instrument', None))}")
            return []
        frame = _norm(ctx.df)
        if frame is None or len(frame) < 40:
            return []
        if self._d1 is None or self._h4 is None:
            return []
        if not self._threaded_ok(frame):
            self.last_error = "foreign-scale/meta threaded frame"
            return []
        try:
            roster_cls = self.roster_cls
            key = _roster_cache_key(
                type(self), roster_cls, ctx,
                (("D1", self._d1), ("H4", self._h4),
                 ("M5", self._m5), ("M15", self._m15),
                 ("H1", self._h1), ("M1", self._m1)))

            def _build_inner():
                pb = roster_cls()
                self._thread_inner(pb)
                return pb.candidates(ctx)

            import sys
            with _pinned_machinery(
                    sys.modules[__name__],
                    sys.modules[
                        "goldenswing.playbooks.signal_sanity"]):
                inner = _roster_inner_cached(
                    key, _build_inner)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException as exc:  # noqa: BLE001 - journaled via last_error
            self.last_error = safe_error_text(exc)
            return []
        # Callback rebinding (round14): the inner
        # producer flipped instrument/identity/threaded
        # bias frames mid-scan.
        if not self._identity_ok() or not _gold_ctx_ok(ctx) \
                or not self._threaded_ok(frame):
            self.last_error = "inner producer rebound identity"
            return []
        times = _times(frame)
        out: list[Candidate] = []
        bad_tf = [tf for tf, f in (("D1", self._d1),
                                   ("H4", self._h4),
                                   ("H1", self._h1),
                                   ("M15", self._m15),
                                   ("M5", self._m5),
                                   ("M1", self._m1))
                  if f is not None and not _spacing_ok(tf, f)]
        if type(self._scan_tf) is str and self._scan_tf \
                and not _spacing_ok(self._scan_tf, frame):
            bad_tf.append(self._scan_tf + "(scan)")
        aware = {pd.DatetimeIndex(f["time"]).tz is not None
                 for f in (frame, self._d1, self._h4, self._h1,
                           self._m15, self._m5, self._m1)
                 if f is not None
                 and list(f.columns).count("time") == 1
                 and pd.api.types.is_datetime64_any_dtype(
                     f["time"])}
        if bad_tf or len(aware) > 1:
            self.last_error = (
                f"mislabelled frame spacing: {bad_tf}"
                if bad_tf else "mixed naive/aware frame clocks")
            return []
        if type(inner) not in (list, tuple):
            self.last_error = "roster producer returned no list"
            return []
        seen_cand = set()
        # perf20b: bias frame facts prepped once per scan
        # (content-keyed across scans), not per candidate.
        bias_d1 = _bias_prep("D1", self._d1) if inner else None
        bias_h4 = _bias_prep("H4", self._h4) if inner else None
        for cand in inner:
            # The inner candidate must be the roster playbook's
            # own: a forged inner name composed under this
            # earner's name routes orders to the wrong thesis.
            if type(getattr(cand, "playbook", None)) is not str \
                    or cand.playbook != self.roster_name:
                continue
            i = _exact_bar_index(
                getattr(cand, "signal_index", None))
            if i is None or i >= len(frame):
                continue
            d = _exact_direction(getattr(cand, "direction", None))
            if d == 0:
                continue
            when = times[i]
            if not (self._bias(self._d1, when, d, tf="D1",
                               _prep=bias_d1)
                    and self._bias(self._h4, when, d, tf="H4",
                                   _prep=bias_h4)):
                continue
            # One snapshot (round14): a flipping inner
            # direction/index answered long/in-range to
            # the bias reads and opposite downstream;
            # the copied signal also kept its raw
            # direction/index unchecked.
            snap = snapshot_signal(
                getattr(getattr(cand, "outcome", None),
                        "signal", None))
            if snap is None or _exact_direction(
                    snap["direction"]) != d \
                    or _exact_bar_index(snap["index"]) != i:
                continue
            sig = cand.outcome.signal
            entry = _finite_number(snap["entry_ref"])
            stop = _finite_number(snap["invalidation"])
            raw_targets = snap["targets"]
            targets = ([_finite_number(t) for t in raw_targets]
                       if type(raw_targets) in (list, tuple)
                       else [])
            exit_i = _exact_bar_index(
                getattr(cand.outcome, "exit_index", None))
            r_inner = _finite_number(
                getattr(cand.outcome, "r_net", None))
            if entry is None or stop is None or entry <= 0 \
                    or stop <= 0 or entry > 10 ** 7 \
                    or not targets or len(targets) > 32 \
                    or any(t is None or t <= 0 for t in targets) \
                    or (entry - stop) * d <= entry * 1e-9 \
                    or (entry - stop) * d > entry \
                    or any((targets[j + 1] - targets[j]) * d
                           <= entry * 1e-9
                           for j in range(len(targets) - 1)) \
                    or (targets[0] - entry) * d <= entry * 1e-9 \
                    or exit_i is None or exit_i < i \
                    or exit_i >= len(frame) \
                    or r_inner is None or abs(r_inner) > 1e6:
                continue
            key = (i, d, entry, stop, targets[0])
            if key in seen_cand:
                continue
            seen_cand.add(key)
            try:
                context = _plain_copy(cand.context) \
                    if isinstance(cand.context, dict) else {}
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S112
                continue
            context.update({
                "entry": entry, "stop": stop,
                "target": targets[0], "targets": targets,
                "direction": d,
                self.name: {"roster": self.roster_name,
                            "bias": "D1+H4 EMA200 aligned",
                            "measured": self.measured},
                "score": SLEEVE_BASE_SCORE,
                "score_kind": "sleeve_placeholder",
            })
            # Inner facts judged whole (round14): secret
            # or dissenting twin facts rode under the
            # overwritten exact keys into the journal.
            if not secret_free_facts(context) \
                    or not geometry_fact_twins_ok(
                        context, direction=d, entry=entry,
                        invalidation=stop,
                        target=targets[0]):
                continue
            # Copy, never mutate the inner roster candidate:
            # its signal/outcome may be ranked under the
            # roster name in the same scan.
            sig = copy.copy(sig)
            sig.kind = self.name
            sig.direction = d
            sig.index = i
            # Unalias from the inner roster signal (ranked
            # under its own name in the same scan): plain
            # normalized geometry, own targets/factors lists.
            sig.entry_ref = entry
            sig.invalidation = stop
            sig.targets = list(targets)
            # Round9: the copied inner signal carried its
            # broker_stop/atr/score/timestamp/zone unchecked
            # under this earner's name, and the copied outcome
            # its entry/hold — normalize to the composed
            # candidate's own facts or drop it at emission.
            broker = _finite_number(snap["broker_stop"])
            sig.broker_stop = broker if broker is not None \
                and 0 < broker <= 10 ** 7 \
                and entry * 1e-9 < (entry - broker) * d <= entry \
                else stop
            atr_v = _finite_number(snap["atr"])
            sig.atr = atr_v if atr_v is not None \
                and 0 <= atr_v <= entry else 0.0
            sig.score = SLEEVE_BASE_SCORE
            sig.timestamp = times[i]
            sig.entry_zone = (entry, entry)
            sig.sweep_index = None
            factors = _plain_copy(snap["factors"] or [])
            sig.factors = factors if type(factors) is list \
                and len(factors) <= 32 and all(
                    clean_text(f) for f in factors) \
                else [self.name]
            sig.live_context = _plain_copy(context)
            outcome = copy.copy(cand.outcome)
            outcome.signal = sig
            outcome.r_net = r_inner
            _g = _finite_number(
                getattr(outcome, "r_gross", None))
            _rk = _finite_number(
                getattr(outcome, "r_risk_usd", None))
            _sp = _finite_number(
                getattr(outcome, "precharged_spread_usd", None))
            if _g is None or _rk is None or _rk <= 0 \
                    or _sp is None or _sp < 0 \
                    or abs((_g - _sp / _rk) - r_inner) \
                    > 1e-6 / _rk + 1e-9:
                outcome.r_gross = None
                outcome.r_risk_usd = None
                outcome.precharged_spread_usd = None
            else:
                outcome.r_gross = float(_g)
                outcome.r_risk_usd = float(_rk)
                outcome.precharged_spread_usd = float(_sp)
            entry_i = _exact_bar_index(
                getattr(cand.outcome, "entry_index", None))
            outcome.entry_index = entry_i if entry_i is not None \
                and i <= entry_i <= exit_i else i
            outcome.exit_index = exit_i
            outcome.hold_bars = exit_i - outcome.entry_index
            if not clean_text(
                    getattr(outcome, "exit_reason", None),
                    limit=128):
                outcome.exit_reason = "open" \
                    if exit_i == len(frame) - 1 else "timeout"
            out.append(Candidate(
                playbook=self.name, outcome=outcome,
                base_score=SLEEVE_BASE_SCORE,
                thesis=(f"{self.name} {'LONG' if d > 0 else 'SHORT'}"
                        f" @ {entry:.2f} — {self.measured}"),
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        if not self._identity_ok():
            return False, "instance identity shadowed"
        if not _gold_ctx_ok(ctx):
            return False, "validated universe is gold"
        facts, err = _setup_facts(context, signal, self.name)
        if facts is None:
            return False, err
        d, entry, stop, target, _ev = facts
        if (entry - stop) * d <= 0:
            return False, "stop on the wrong side"
        if (target - entry) * d <= 0:
            return False, "target behind entry"
        return True, ""


class FvgMidlineHierPlaybook(_RosterHierBase):
    name = "fvg_midline_hier"
    roster_name = "fvg_midline"
    measured = ("D1+H4 EMA200 aligned +0.920R n=66 halves "
                "+0.966/+0.875 (roster base +0.716R n=218; "
                "roster lane predeclared)")
    description = ("FVG midline roster producer inside D1+H4 "
                   "EMA200 hierarchy bias")
    context_description = (
        "H1 entries, any session. Needs threaded D1+H4 frames; "
        "without them it produces nothing.")

    @property
    def roster_cls(self):
        from .fvg_midline import FVGMidlinePlaybook
        return FVGMidlinePlaybook


class KillzoneHierPlaybook(_RosterHierBase):
    name = "killzone_hier"
    roster_name = "killzone_open"
    measured = ("D1+H4 EMA200 aligned +0.532R n=94 halves "
                "+0.654/+0.411 (roster base +0.485R n=189; "
                "roster lane predeclared)")
    description = ("Killzone-open roster producer inside D1+H4 "
                   "EMA200 hierarchy bias")
    context_description = (
        "H1 entries, any session. Needs threaded D1+H4 frames; "
        "without them it produces nothing.")

    @property
    def roster_cls(self):
        from .killzone_open import KillzoneOpenPlaybook
        return KillzoneOpenPlaybook


class AuctionRejectionHierPlaybook(_RosterHierBase):
    """Auction value-rejection family producer inside D1+H4
    EMA200 hierarchy bias (families lane 2026-12-12,
    scripts/families_hier_variants.py, predeclared): hier
    +0.527R n=33 halves +0.522/+0.531 vs family base +0.189R
    n=72 (h1 negative); counter -0.160R.  M15 trigger frame,
    H1 formation threaded from the earner frames."""

    name = "auction_rejection_hier"
    roster_name = "auction_value_rejection"
    _scan_tf = "M15"
    measured = ("D1+H4 EMA200 aligned +0.527R n=33 halves "
                "+0.522/+0.531 (family base +0.189R n=72; "
                "families lane predeclared)")
    description = ("Auction value-rejection family producer "
                   "inside D1+H4 EMA200 hierarchy bias")
    context_description = (
        "M15 entries, any session. Needs threaded H1/D1/H4 "
        "frames; without them it produces nothing.")

    @property
    def roster_cls(self):
        from .auction_value import AuctionValueRejectionPlaybook
        return AuctionValueRejectionPlaybook

    def _thread_inner(self, pb) -> None:
        pb.set_formation(self._h1, "H1")


class QmM5HierPlaybook(_RosterHierBase):
    """QM M5 producer inside D1+H4 EMA200 hierarchy bias
    (qmlevels lane 2026-12-12, scripts/qmlevels_hier_variants.py,
    predeclared; spread-charged simulator): hier +0.371R n=325
    halves +0.594/+0.149 vs QM M5 base +0.265R n=775; counter
    +0.167R.  Distinct from qm_m5_hier_m1 (M1 BOS trigger shape)."""

    name = "qm_m5_hier"
    roster_name = "qm_m5"
    _scan_tf = "M5"
    measured = ("D1+H4 EMA200 aligned +0.371R n=325 halves "
                "+0.594/+0.149 (qm_m5 base +0.265R n=775; "
                "qmlevels lane predeclared, spread charged)")
    description = ("Quasimodo M5 producer inside D1+H4 EMA200 "
                   "hierarchy bias")
    context_description = (
        "M5 entries, any session. Needs threaded D1+H4 frames; "
        "without them it produces nothing.")

    @property
    def roster_cls(self):
        from .qm_m5 import QMM5Playbook
        return QMM5Playbook


class QmM15HierPlaybook(_RosterHierBase):
    """QM M15 producer inside D1+H4 EMA200 hierarchy bias
    (qmlevels lane, predeclared): hier +0.524R n=104 halves
    +0.924/+0.125 vs QM M15 base +0.277R n=252; counter +0.048R
    (h2 negative) — hierarchy is the earner."""

    name = "qm_m15_hier"
    roster_name = "qm_m15"
    _scan_tf = "M15"
    measured = ("D1+H4 EMA200 aligned +0.524R n=104 halves "
                "+0.924/+0.125 (qm_m15 base +0.277R n=252; "
                "qmlevels lane predeclared, spread charged)")
    description = ("Quasimodo M15 producer inside D1+H4 EMA200 "
                   "hierarchy bias")
    context_description = (
        "M15 entries, any session. Needs threaded D1+H4 frames; "
        "without them it produces nothing.")

    @property
    def roster_cls(self):
        from .qm_m15 import QMM15Playbook
        return QMM15Playbook


class QmM15DailyHierPlaybook(QmM15HierPlaybook):
    """QM M15 + causal D1 EMA100 daily bias + D1+H4 EMA200
    hierarchy (qmlevels lane, predeclared): hier +0.254R n=66
    halves +0.012/+0.495 vs causal daily-bias base +0.072R n=88
    (h1 negative); counter -0.611R n=3.  The daily bias is read
    causally per candidate (EMA100 slope over completed days as
    of the touch), never today's bias over history."""

    name = "qm_m15_daily_hier"
    roster_name = "qm_m15_daily"
    measured = ("daily-bias + D1+H4 EMA200 aligned +0.254R n=66 "
                "halves +0.012/+0.495 (causal qm_m15_daily base "
                "+0.072R n=88; qmlevels lane predeclared)")
    description = ("Quasimodo M15 with causal daily bias inside "
                   "D1+H4 EMA200 hierarchy bias")

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        out = super().candidates(ctx)
        if not out or self._d1 is None:
            return []
        from .qm_m15_daily import D1_BIAS_DAYS, D1_EMA_LEN, _ema
        if not _spacing_ok("D1", self._d1):
            return []
        closes = self._d1["close"].to_numpy(dtype=float)
        if len(closes) < D1_EMA_LEN + D1_BIAS_DAYS + 1:
            return []
        ema = _ema(closes, D1_EMA_LEN)
        times = _times(self._d1)
        frame = _norm(ctx.df)
        if frame is None:
            return []
        frame_times = _times(frame)
        kept: list[Candidate] = []
        for cand in out:
            when = frame_times[cand.signal_index]
            # Last D1 bar opened by the touch; its slope read is
            # over the completed days before it (d1_bias_from_frame
            # on the truncated frame — EMA is causal, same values).
            i = int(times.searchsorted(when, side="right")) - 1
            if i < D1_EMA_LEN + D1_BIAS_DAYS:
                continue
            tail = ema[i - D1_BIAS_DAYS:i]
            if all(tail[j + 1] > tail[j]
                   for j in range(len(tail) - 1)):
                bias = 1
            elif all(tail[j + 1] < tail[j]
                     for j in range(len(tail) - 1)):
                bias = -1
            else:
                bias = 0
            if bias == cand.direction:
                kept.append(cand)
        return kept
