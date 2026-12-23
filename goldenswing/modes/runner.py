"""Independent per-mode harness runs + the swing routing study.

Independence contract: every run builds its OWN data frame, reader
pass, feature attach and detector instance.  Nothing mutable is
shared between modes, and the routing study's OFF and ON runs are
separate reads too — the only thing that crosses from OFF to ON is
the measured RouteTable itself, which is the method, not leakage.

The swing run uses the canonical Phase 1–4 caches (``load_gold_h1`` /
``load_peers``) so the Combo A book must reproduce VALIDATION.md
exactly (+25.62% / PF 1.22 / 199 trades); the sub-hourly modes fetch
their own 60-day caches via modes.data.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from ..backtest.data import load_gold_h1, load_peers
from ..backtest.harness import (ExitConfig, book_metrics, build_book,
                                simulate_signal_v2, slice_stats)
from ..features.engine import read_and_featurize
from ..golden.detector import GoldenSignal, GoldenSwingDetector
from ..intelligence.data import plain_tz
from ..reader.state import MarketState
from .config import SWING, ModeConfig, _authority_name, _safe_repr
from .data import load_mode_universe
from .routing import RouteTable, build_matrix, derive_route_table
from .simulate import simulate_scalp


_NUMPY_SCALARS = frozenset({
    "float16", "float32", "float64", "longdouble",
    "int8", "int16", "int32", "int64",
    "uint8", "uint16", "uint32", "uint64"})
_NUMPY_INTS = frozenset({
    "int8", "int16", "int32", "int64",
    "uint8", "uint16", "uint32", "uint64"})


def _finite(v) -> float | None:
    # Stored value, never a lying subclass's __float__: cost
    # stored 0.45 with __float__ 0.0 booked a zero-cost book as
    # real-cost, score stored 10 with __float__ 99 cleared the
    # >=60 shadow grade (modes6a).  Exact Decimal/Fraction/
    # numpy scalars are honest dress (modes7a); masked and
    # subclass shapes stay absent.
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, float):
            f = float.__float__(v)
        elif isinstance(v, int):
            f = float(int.__int__(v))
        elif type(v) in (Decimal, Fraction):
            if type(v) is Decimal and not v.is_finite():
                return None
            f = float(v)
        elif type(v).__module__ == "numpy" \
                and type(v).__name__ in _NUMPY_SCALARS:
            f = float(v)
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _plain_int(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return int.__int__(v)
    if (type(v) is Decimal and v.is_finite()
            and v == v.to_integral_value()
            or type(v) is Fraction and v.denominator == 1) \
            and abs(v) <= 10 ** 15:
        return int(v)
    if type(v).__module__ == "numpy" \
            and type(v).__name__ in _NUMPY_INTS:
        return int(v)
    return None


def _plain_bool(v):
    """Exact bool dress: Python bool or numpy bool_ scalar."""
    if isinstance(v, bool):
        return v
    if type(v).__module__ == "numpy" \
            and type(v).__name__ == "bool_":
        return bool(v)
    return None


def _score_at_least(outcome, threshold) -> bool:
    score = _finite(getattr(getattr(outcome, "signal", None),
                            "score", None))
    thr = _finite(threshold)
    return score is not None and thr is not None and score >= thr


def signal_passes_mode(mode: ModeConfig, state: MarketState,
                       sig: GoldenSignal) -> bool:
    """The mode's entry filters, applied to a scanned signal.

    Pure function of (mode, state at the signal bar, signal) — the
    killzone tag, setup kind and displacement strength are all known
    at the signal bar's close, so filtering leaks nothing.
    """
    # Direction is exactly +/-1 (0/2 used to read the bear side and
    # pass), killzone is exactly True ("false" is truthy), and a
    # corrupt displacement never passes (NaN < min is False, so a
    # NaN read used to clear the fast-scalp strength gate).
    if state is None or sig is None or mode is None:
        return False
    sig_index = _plain_int(getattr(sig, "index", None))
    state_index = _plain_int(getattr(state, "index", None))
    if sig_index is None or sig_index < 0 \
            or state_index != sig_index:
        # The state must be THIS signal bar's read: a later bar's
        # killzone/displacement passing the filter is lookahead,
        # and a junk state passed swing mode (no filters) outright.
        return False
    d = _plain_int(getattr(sig, "direction", None))
    if d not in (1, -1):
        return False
    # Stored kind: a lying __eq__/__hash__ must not pass
    # "sweep_reversal" through a continuation-only filter.
    kind = getattr(sig, "kind", None)
    kind = str.__str__(kind) if isinstance(kind, str) else kind
    if kind not in ("continuation", "sweep_reversal"):
        # Junk kind (list/123/None, or a kind the detector never
        # emits) must fail closed, not raise on an unhashable
        # membership test or pass when unrestricted (modes10b).
        return False
    score = _finite(getattr(sig, "score", None))
    if score is None or not 0.0 <= score <= 100.0:
        return False
    # A parseable signal stamp naming another instant than the
    # state bar is a misattributed read, however the indexes
    # agree; placeholder stamps carry no clock claim (modes10b).
    def _stamp(v):
        if v is None:
            return None
        # Evil tzinfo (feed13b): a tz whose utcoffset raises or
        # flips is a forged clock, never a placeholder stamp.
        tz = getattr(v, "tzinfo", None)
        if tz is not None and not plain_tz(tz):
            return False
        try:
            ts = pd.Timestamp(str.__str__(v)) \
                if isinstance(v, str) else pd.Timestamp(v)
        except Exception:  # noqa: BLE001 - evil clock dress
            return False if tz is not None else None
        if pd.isna(ts):
            return None
        if ts.tzinfo is not None:
            try:
                offset = ts.utcoffset()
            except Exception:  # noqa: BLE001 - evil tzinfo
                return False
            if offset is None or not (
                    -12 * 3600 <= offset.total_seconds()
                    <= 14 * 3600):
                return False   # impossible civil offset
        return ts
    sig_ts = _stamp(getattr(sig, "timestamp", None))
    state_ts = _stamp(getattr(state, "timestamp", None))
    if sig_ts is False or state_ts is False:
        return False
    if sig_ts is not None and state_ts is not None:
        if sig_ts.tzinfo is None and state_ts.tzinfo is not None:
            sig_ts = sig_ts.tz_localize("UTC")
        elif sig_ts.tzinfo is not None and state_ts.tzinfo is None:
            state_ts = state_ts.tz_localize("UTC")
        if int(sig_ts.value) != int(state_ts.value):
            return False
    # Present-but-junk mode identity: an authority-claiming name
    # or a NaN/zero threshold on a duck mode must not pass entry
    # filters as a configured mode (feed11b).  Absent fields
    # carry no claim (the duck-filter shape).
    _mode_name = getattr(mode, "name", None)
    if _mode_name is not None and _authority_name(_mode_name):
        return False
    _mode_thr = getattr(mode, "threshold", None)
    if _mode_thr is not None:
        _thr = _finite(_mode_thr)
        if _thr is None or not 1.0 <= _thr <= 100.0:
            return False
    # Present-but-junk run fields likewise (feed12b): a duck
    # mode claiming exit_style='live_trading', a 9999d interval,
    # negative cost or zero horizon is not a configured mode.
    # Absent fields keep the duck-filter shape.
    _exit = getattr(mode, "exit_style", None)
    if _exit is not None and (
            str.__str__(_exit) if isinstance(_exit, str)
            else _exit) not in ("swing_v2", "nearest_pool"):
        return False
    _interval = getattr(mode, "interval", None)
    if _interval is not None:
        _iv = str.__str__(_interval) \
            if isinstance(_interval, str) else None
        _m = None
        if _iv is not None:
            _m = re.fullmatch(r"([1-9][0-9]{0,3})(m|h|d)", _iv)
        if _m is None or int(_m.group(1)) * {
                "m": 1, "h": 60, "d": 1440}[_m.group(2)] \
                > 31 * 24 * 60:
            return False
    _cost = getattr(mode, "cost_per_oz", None)
    if _cost is not None:
        _cost_f = _finite(_cost)
        if _cost_f is None or _cost_f < 0 or _cost_f > 10_000.0 \
                or 0.0 < _cost_f < 1e-9:
            return False
    _horizon = getattr(mode, "horizon", None)
    if _horizon is not None:
        _hz = _plain_int(_horizon)
        if _hz is None or not 1 <= _hz <= 1_000_000:
            return False
    killzone_only = _plain_bool(getattr(mode, "killzone_only", None))
    if killzone_only is None:
        # 1 / "true" on a duck-typed mode switched the filter OFF.
        return False
    if killzone_only and _plain_bool(
            getattr(state, "killzone", None)) is not True:
        return False
    kinds = getattr(mode, "allowed_kinds", None)
    if isinstance(kinds, str):
        kinds = frozenset({str.__str__(kinds)})
    elif kinds is not None:
        if isinstance(kinds, list):
            kinds = list.copy(kinds)
        elif isinstance(kinds, tuple):
            kinds = tuple.__getitem__(kinds, slice(None))
        elif isinstance(kinds, frozenset):
            kinds = frozenset.copy(kinds)
        elif isinstance(kinds, set):
            kinds = set.copy(kinds)
        else:
            return False
        if not all(isinstance(k, str) for k in kinds):
            return False
        kinds = frozenset(str.__str__(k) for k in kinds)
    if kinds is not None and (
            not kinds or any(k not in ("continuation",
                                       "sweep_reversal")
                             for k in kinds)):
        # A junk kind beside the honest one is a filter the
        # detector vocabulary never issued (feed12b).
        return False
    if kinds is not None and kind not in kinds:
        return False
    md = _finite(getattr(mode, "min_displacement", None))
    if md is None or md < 0 or md > 100.0 or 0.0 < md < 1e-9:
        # A negative displacement floor on a duck-typed mode used
        # to switch the strength filter OFF (md > 0 was the only
        # gate); a huge int crashed math.isfinite.  An epsilon
        # floor is the filter OFF in every measured sense while
        # reading configured, and >100 ATR is outside the config
        # vocabulary (modes9c); exact 0 is honest.
        return False
    if md > 0.0:
        disp = _finite(getattr(state, "bull_disp_3", None) if d == 1
                       else getattr(state, "bear_disp_3", None))
        if disp is None or disp < md:
            return False
    return True


def _years(df: pd.DataFrame) -> float:
    # Empty / non-datetime / unsorted clocks have no honest span:
    # 0.0 (book_metrics already treats years<=0 as unmeasured)
    # instead of a crash or negative years.
    try:
        if df is None or len(df) < 2 \
                or not isinstance(df.index, pd.DatetimeIndex) \
                or not plain_tz(df.index.tz) or df.index.hasnans \
                or not df.index.is_monotonic_increasing \
                or df.index.duplicated().any() \
                or df.index[-1] > pd.Timestamp.now(tz="UTC"):
            # A naive clock has no honest span either (data.py
            # refuses to localize one by guess); duplicate stamps
            # invent bars at one instant; a future end stamp is
            # lookahead evidence, not a measured span (modes7a).
            return 0.0
        span_days = (df.index[-1] - df.index[0]).total_seconds() / 86400.0
    except (TypeError, ValueError, AttributeError):
        return 0.0
    years = span_days / 365.25
    return years if math.isfinite(years) and years > 0 else 0.0


def _own_frame(df):
    return df.copy(deep=True) if isinstance(df, pd.DataFrame) else df


def _own_peers(peers, gold):
    """Independent peer copies for one run: a frame aliased
    across peer slots (or the gold frame itself as a peer) is
    fabricated RS agreement — those slots read unavailable and
    featurize as absent, never as two agreeing peers (modes9c).
    Returns (peers_for_featurize, peers_available)."""
    items = list(dict.copy(peers).items()) \
        if isinstance(peers, dict) else []
    seen_ids = {}
    aliased = set()
    for k, v in items:
        if isinstance(v, pd.DataFrame):
            if v is gold or id(v) in seen_ids:
                aliased.add(k)
                if id(v) in seen_ids:
                    aliased.add(seen_ids[id(v)])
            else:
                seen_ids[id(v)] = k
    # Peer identity at this seam too: a gold-scale frame in the
    # silver slot, or an hourly peer under 15m gold, is fabricated
    # RS agreement reading available (modes10b).  Unknown slots
    # carry no scale claim; spacing must match gold's clock.
    _peer_scale = {"silver": (5.0, 1_000.0),
                   "dollar": (20.0, 1_000.0)}
    def _peer_ok(k, v):
        # Exact slot identity only (feed12b): a respelled or
        # unknown slot ("Silver", "dxy", "moon") carrying a
        # gold-scale frame read available with no scale claim
        # judged.  The loader issues exactly silver/dollar.
        band = _peer_scale.get(k) if type(k) is str else None
        if band is None:
            return False
        # A future/naive/duplicated peer clock is lookahead or
        # fabricated alignment, however right the scale is.
        if type(v.index) is not pd.DatetimeIndex \
                or not plain_tz(v.index.tz) or v.index.hasnans \
                or not v.index.is_monotonic_increasing \
                or v.index.duplicated().any() \
                or (len(v) and v.index.max()
                    > pd.Timestamp.now(tz="UTC")):
            return False
        try:
            closes = v["close"].to_numpy(dtype=float)
            finite = closes[np.isfinite(closes)]
        except (TypeError, ValueError, AttributeError,
                KeyError):
            return False
        if not len(finite) or len(finite) < 0.9 * len(closes) \
                or not bool(((finite >= band[0])
                             & (finite <= band[1])).all()):
            return False
        if isinstance(gold, pd.DataFrame) \
                and type(v.index) is pd.DatetimeIndex \
                and type(gold.index) is pd.DatetimeIndex \
                and len(v) >= 2 and len(gold) >= 2:
            peer_step = float(pd.Series(v.index).diff().dropna()
                              .dt.total_seconds().median())
            gold_step = float(pd.Series(gold.index).diff().dropna()
                              .dt.total_seconds().median())
            if not (math.isfinite(peer_step)
                    and math.isfinite(gold_step)
                    and gold_step > 0
                    and 0.9 * gold_step <= peer_step
                    <= 1.1 * gold_step):
                return False
        return True
    own = {}
    available = {}
    for k, v in items:
        ok = isinstance(v, pd.DataFrame) and len(v) > 100 \
            and k not in aliased and _peer_ok(k, v)
        available[k] = bool(ok)
        own[k] = v.copy(deep=True) if ok else None
    return own, available


def _simulate(mode: ModeConfig, df: pd.DataFrame, signals, cost: float):
    cost_f = _finite(cost)
    if cost_f is None or cost_f < 0 or cost_f > 10_000.0 \
            or 0.0 < cost_f < 1e-4:
        # Epsilon cost is a zero-cost book reading as real-cost
        # (harness quote-precision floor; exact 0 is honest).
        raise ValueError(f"cost must be finite and >= 0, got "
                         f"{_safe_repr(cost)}")
    # Stored exit_style: a lying __eq__ rerouted nearest_pool
    # signals into the swing simulator (modes6a).
    _mode_name = getattr(mode, "name", None)
    if _mode_name is not None and _authority_name(_mode_name):
        # An authority-dressed duck mode minting outcomes is a
        # tier claim the backtest never ran in (feed12b).
        raise ValueError("mode name must not claim an authority "
                         f"mode, got {_safe_repr(_mode_name)}")
    exit_style = getattr(mode, "exit_style", None)
    exit_style = str.__str__(exit_style) \
        if isinstance(exit_style, str) else exit_style
    if exit_style not in ("swing_v2", "nearest_pool"):
        raise ValueError(f"unknown exit_style "
                         f"{_safe_repr(exit_style)} "
                         f"— refusing to guess a simulator")
    # Snapshot once: a flipping horizon/buffer property must
    # not re-plan later signals in the same book (modes7a).
    horizon = getattr(mode, "horizon", None)
    stop_buffer = getattr(mode, "stop_buffer_atr", None)
    # Foreign-scale tape (EURUSD/silver) in a gold mode refuses
    # whole, both simulator arms: modern gold never prints
    # under $50 (modes9c).  Judged by print share, not the
    # median alone: a bimodal tape with a gold median and a
    # foreign tail minted a -195R stop outcome (feed12b),
    # while one corrupt print is a corrupt bar the simulators
    # already void, not a foreign instrument.  An unjudgeable
    # frame stays absent through the simulators themselves.
    try:
        _prints = _foreign_prints = 0
        if type(df) is pd.DataFrame:
            for _col in ("open", "high", "low", "close"):
                if _col not in df.columns:
                    continue
                _values = df[_col].to_numpy(dtype=float)
                _finite_vals = _values[np.isfinite(_values)]
                _prints += len(_finite_vals)
                _foreign_prints += int(((_finite_vals < 50.0)
                                        | (_finite_vals
                                           > 1_000_000.0)).sum())
        _foreign = _prints > 0 and _foreign_prints > max(
            4, 0.1 * _prints)
    except (TypeError, ValueError, AttributeError):
        _foreign = False
    if _foreign:
        raise ValueError(
            "frame scale is not gold — refusing "
            "to simulate a foreign instrument as gold")
    # Snapshot the signal list: a getter growing the caller's
    # list mid-run must not mint extra outcomes (modes9c).
    # Bounded consumption: an endless/hostile container refuses
    # loudly; a scan carries at most a few signals per bar
    # (feed11b).
    _cap = max(64, (len(df) if isinstance(df, pd.DataFrame)
                    else 0) * 2 + 16)
    if isinstance(signals, (str, bytes, dict, set, frozenset)):
        # A dict silently simulated its keys to an empty book;
        # a set has no scan order to book in (feed12b).
        raise ValueError(  # noqa: TRY004 - refusal shape
            "signals must be an ordered scan container, got "
            f"{_safe_repr(signals)}")
    if isinstance(signals, list):
        signals = list.copy(signals)
    elif isinstance(signals, tuple):
        signals = tuple.__getitem__(signals, slice(None))
    else:
        bounded = []
        for _sig in signals:
            bounded.append(_sig)
            if len(bounded) > _cap:
                raise ValueError(
                    "signal container exceeds any honest scan "
                    "for this frame — refusing to simulate")
        signals = bounded
    if len(signals) > _cap:
        raise ValueError(
            "signal container exceeds any honest scan for this "
            "frame — refusing to simulate")
    out = []
    seen_signals = set()
    for sig in signals:
        # The same signal object listed thrice mints one outcome,
        # not a triple-counted book (feed11b).  Distinct twin
        # objects are the caller's list as given (modes7a).
        if id(sig) in seen_signals:
            continue
        seen_signals.add(id(sig))
        if exit_style == "swing_v2":
            o = simulate_signal_v2(df, sig, ExitConfig(cost=cost_f))
        else:
            o = simulate_scalp(
                df, sig, horizon=horizon,
                cost=cost_f, stop_buffer_atr=stop_buffer)
        if o is not None:
            out.append(o)
    return out


@dataclass
class ModeRun:
    mode: ModeConfig
    bars: int
    start: str
    end: str
    years: float
    peers_available: dict = field(default_factory=dict)
    n_scanned: int = 0        # signals out of the detector scan
    n_filtered: int = 0       # after the mode's entry filters
    n_simulated: int = 0      # outcomes actually produced
    book: dict = field(default_factory=dict)          # @ threshold, real cost
    book_zero_cost: dict = field(default_factory=dict)
    shadow: dict = field(default_factory=dict)        # all outcomes
    shadow60: dict = field(default_factory=dict)
    cost_r_mean: float | None = None    # scalp modes only (per-outcome)
    cost_r_median: float | None = None
    cost_r_p90: float | None = None
    exit_mix: dict = field(default_factory=dict)


def run_mode(mode: ModeConfig, refresh: bool = False) -> ModeRun:
    if not isinstance(mode, ModeConfig):
        raise ValueError(  # noqa: TRY004 - refusal shape
            f"mode must be a ModeConfig, got {_safe_repr(mode)}")
    mode = mode.validated()   # forged fields refused, not run
    if not isinstance(refresh, bool):
        raise ValueError(  # noqa: TRY004 - refusal shape
            f"refresh must be bool, got {_safe_repr(refresh)}")
    if mode.interval == "1h":
        df = load_gold_h1(refresh=refresh)
        peers = load_peers(refresh=refresh)
    else:
        df, peers = load_mode_universe(mode.interval, mode.period,
                                       refresh=refresh)
    if df is None or len(df) == 0:
        raise RuntimeError(
            f"gold {mode.interval} data unavailable — mode cannot run")
    years = _years(df)
    # Own copies: featurize/simulate mutation must never reach
    # the loader's cached frame or another mode's read (modes9c).
    peers, peers_available = _own_peers(peers, df)
    df = _own_frame(df)
    states = read_and_featurize(df, peers)
    detector = GoldenSwingDetector(mode.detector_config())
    scanned = detector.scan(states)
    if isinstance(scanned, list):
        scanned = list.copy(scanned)
    elif isinstance(scanned, tuple):
        scanned = tuple.__getitem__(scanned, slice(None))
    else:
        scanned = list(scanned)
    signals = []
    for s in scanned:
        # One index read per signal: a flipping index property
        # must not validate one bar and filter on another.
        idx = _plain_int(getattr(s, "index", None))
        if idx is not None and 0 <= idx < len(states) \
                and signal_passes_mode(mode, states[idx], s):
            signals.append(s)

    outcomes = _simulate(mode, df, signals, mode.cost_per_oz)
    outcomes0 = _simulate(mode, df, signals, 0.0)

    run = ModeRun(
        mode=mode, bars=len(df), start=str(df.index[0]),
        end=str(df.index[-1]), years=years,
        peers_available=peers_available,
        n_scanned=len(scanned), n_filtered=len(signals),
        n_simulated=len(outcomes),
        book=book_metrics(build_book(outcomes, mode.threshold), years),
        book_zero_cost=book_metrics(
            build_book(outcomes0, mode.threshold), years),
        shadow=slice_stats(outcomes),
        shadow60=slice_stats([o for o in outcomes
                              if _score_at_least(o, mode.threshold)]),
    )
    cost_rs = [_finite(getattr(o, "cost_r", None)) for o in outcomes]
    cost_rs = [c for c in cost_rs if c is not None and 0 <= c <= 1e6]
    if cost_rs:
        crs = np.array(cost_rs)
        run.cost_r_mean = float(crs.mean())
        run.cost_r_median = float(np.median(crs))
        run.cost_r_p90 = float(np.percentile(crs, 90))
        book = build_book(outcomes, mode.threshold)
        if book:
            breasons = [str.__str__(r) if isinstance(r, str) else r
                        for r in (getattr(o, "exit_reason", None)
                                  for o in book)]
            run.exit_mix = {r: 100.0 * breasons.count(r) / len(breasons)
                            for r in ("target", "stop", "timeout")
                            if breasons.count(r)}
    return run


# ------------------------------------------------------------ routing study
@dataclass
class RoutingStudy:
    bars: int
    start: str
    end: str
    years: float
    cells: dict = field(default_factory=dict)
    table: RouteTable | None = None
    n_signals_off: int = 0
    n_signals_on: int = 0
    off_book60: dict = field(default_factory=dict)
    off_book50: dict = field(default_factory=dict)
    off_shadow60: dict = field(default_factory=dict)
    on_book60: dict = field(default_factory=dict)
    on_book50: dict = field(default_factory=dict)
    on_shadow60: dict = field(default_factory=dict)


def run_swing_routing(refresh: bool = False) -> RoutingStudy:
    """OFF run (Combo A, no routing) → matrix from its shadow book →
    route table → ON run (fresh read, same config + table)."""
    if not isinstance(refresh, bool):
        raise ValueError(  # noqa: TRY004 - refusal shape
            f"refresh must be bool, got {_safe_repr(refresh)}")
    df = load_gold_h1(refresh=refresh)
    peers = load_peers(refresh=refresh)
    if df is None or len(df) == 0:
        raise RuntimeError("gold 1h data unavailable — routing "
                           "study cannot run")
    years = _years(df)

    # OFF — an independent read, exactly the validated Combo A
    # run, on its OWN frame copies (modes9c).
    peers_off, _avail = _own_peers(peers, df)
    df_off = _own_frame(df)
    states_off = read_and_featurize(df_off, peers_off)
    det_off = GoldenSwingDetector(SWING.detector_config())
    signals_off = det_off.scan(states_off)
    outcomes_off = _simulate(SWING, df_off, signals_off,
                             SWING.cost_per_oz)

    cells = build_matrix(outcomes_off, states_off)
    table = derive_route_table(cells, golden_threshold=SWING.threshold)

    # ON — a second, independent read on fresh copies; the ONLY
    # difference is the measured route table riding on the
    # detector config.
    peers_on, _avail = _own_peers(peers, df)
    df_on = _own_frame(df)
    states_on = read_and_featurize(df_on, peers_on)
    det_on = GoldenSwingDetector(SWING.detector_config(route_table=table))
    signals_on = det_on.scan(states_on)
    outcomes_on = _simulate(SWING, df_on, signals_on, SWING.cost_per_oz)

    return RoutingStudy(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        years=years, cells=cells, table=table,
        n_signals_off=len(outcomes_off), n_signals_on=len(outcomes_on),
        off_book60=book_metrics(build_book(outcomes_off, 60.0), years),
        off_book50=book_metrics(build_book(outcomes_off, 50.0), years),
        off_shadow60=slice_stats([o for o in outcomes_off
                                  if _score_at_least(o, 60.0)]),
        on_book60=book_metrics(build_book(outcomes_on, 60.0), years),
        on_book50=book_metrics(build_book(outcomes_on, 50.0), years),
        on_shadow60=slice_stats([o for o in outcomes_on
                                 if _score_at_least(o, 60.0)]),
    )
