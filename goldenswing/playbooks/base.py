"""Playbook interface (Phase 9).

A playbook is a self-contained entry system: it scans chart state for
its setup, fires its trigger, and simulates its outcome with the EXACT
machinery it was validated with.  The confluence engine never
re-simulates and never edits a playbook's outcome — it only ranks
pre-simulated candidates and decides which (if any) enters the book.
"""
from __future__ import annotations

import abc
import copy
import functools
import inspect
import math
import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..reader.state import MarketState

#: Exact numeric scalar types a producer may legitimately emit
#: (plain int/float, or a numpy scalar read off a frame/array).
#: A SUBCLASS of int/float is never exact: one overriding
#: __eq__/__float__ fabricates a direction/price the trigger
#: never declared (EvilInt(2) == 1 read as a long, direction 2
#: leaked downstream) while reading identically in the journal.
_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)
_INAT = np.iinfo(np.int64).min  # NaT in asi8 units


def _plain_copy(value, _seen=frozenset()):
    """A plain, unaliased copy of fact data: dict/list/tuple/set
    subclasses become plain containers, str/int/float subclasses
    become their plain content, anything else deep-copies (an
    uncopyable field rides by reference).  Caller mutation after
    emission — or a lying container — can never rewrite a
    candidate's facts, a trigger snapshot or a verdict's costs.
    Cycles read as empty containers, never a recursion crash."""
    if isinstance(value, dict):
        if id(value) in _seen:
            return {}
        seen = _seen | {id(value)}
        return {_plain_copy(k, seen): _plain_copy(v, seen)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        if id(value) in _seen:
            return [] if isinstance(value, list) else ()
        seen = _seen | {id(value)}
        items = [_plain_copy(v, seen) for v in value]
        return items if isinstance(value, list) else tuple(items)
    if isinstance(value, (set, frozenset)):
        try:
            return {_plain_copy(v, _seen) for v in value}
        except TypeError:
            return set(value)
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    return _safe_deepcopy(value)


def canonical_instrument(symbol: str) -> str:
    """Map a broker symbol to the validated asset name.

    Brokers spell the same asset differently (Exness gold is
    ``XAUUSDm``, other brokers use ``XAUUSD.r`` / ``XAUUSD.pro``).
    The playbooks' required-context tripwires validate the ASSET
    (gold, H1), not the broker's spelling — so the broker symbol
    belongs to orders/positions/specs, never to ``EngineContext``.
    Any ``XAUUSD*`` variant canonicalizes to ``XAUUSD``; anything
    else passes through unchanged, so a genuinely wrong instrument
    (e.g. EURUSD) still trips the tripwire exactly as before.
    """
    if type(symbol) is not str:
        # A str subclass overriding strip/upper canonicalizes a
        # forged instrument (EURUSD content, XAUUSD strip) past
        # the tripwire; homoglyph/fullwidth spellings never match
        # the ASCII pattern below and trip it as themselves.
        return ""
    s = symbol.strip().upper()
    # Only a real broker suffix canonicalizes (single letter:
    # XAUUSDm; separated tag: XAUUSD.r / .pro / _i).  A forged
    # XAUUSDXYZ / XAUUSD_evil is a different instrument and must
    # trip the tripwire, not ride gold's validation.
    if re.fullmatch(r"XAUUSD([A-Z]|[._-][A-Z0-9]{1,3})?", s):
        return "XAUUSD"
    return s


def _exact_direction(value) -> int:
    """Exactly +1/-1, else 0.  ``int(1.9)`` truncating to a long,
    ``True`` as a long and ``"1"`` as a long all fabricate a side
    the trigger never declared; NaN/inf/text must not raise."""
    if type(value) not in _EXACT_NUMBERS:
        return 0
    out = float(value)
    return int(out) if out in (1.0, -1.0) else 0


def _finite_number(value) -> float | None:
    """An exact finite number (never bool/text), else None."""
    if type(value) not in _EXACT_NUMBERS:
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _positive_price(value) -> float | None:
    # Absurd-price bound (gold trades in the thousands; the
    # bar-index cap's analogue): 1e308 geometry overflows
    # sizing/friction arithmetic downstream.
    out = _finite_number(value)
    return out if out is not None and 0 < out <= 10 ** 7 else None


def sound_spread(value, default: float = 0.24) -> float:
    """A spread a playbook may charge: exact finite number in
    [0, 100], else the measured default.  ``float(spread)``
    accepted -1 (fabricated R profit in fallback sims), NaN
    (passed every friction comparison), inf, text and True."""
    out = _finite_number(value)
    if out is None or out < 0 or out > 100:
        fallback = _finite_number(default)
        return fallback if fallback is not None \
            and 0 <= fallback <= 100 else 0.24
    return out


def sound_ohlc_frame(df) -> bool:
    """A frame a playbook may scan: real DataFrame carrying all
    four OHLC columns exactly once as real numeric (never
    bool/text/object/complex) dtypes, with every bar possible:
    finite, positive, high >= low, open/close inside
    [low, high] (1e-6 relative tolerance for float32 rounding).
    Anything else is corrupt input — absent, never a crash and
    never a fabricated candidate.  Duplicate columns made
    ``df[col]`` a DataFrame (no ``.dtype`` — the whole roster
    crashed); complex prices discarded their imaginary part;
    impossible bars crashed the FVG-tracker playbooks and
    fabricated candidates in others (play3 lane)."""
    if type(df) is not pd.DataFrame:
        # A DataFrame subclass can lie about columns/length/
        # values per read; producers emit plain frames.
        return False
    cols = list(df.columns)
    for col in ("open", "high", "low", "close"):
        if cols.count(col) != 1:
            return False
        dtype = df[col].dtype
        if pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype) \
                or not pd.api.types.is_numeric_dtype(dtype):
            return False
    # Time must not run backwards: an unsorted frame is
    # lookahead by construction (asof/searchsorted reads pick
    # future bars).  Duplicates stay readable here (naive local
    # DST repeats); producers needing strictness check it.
    if isinstance(df.index, pd.DatetimeIndex) and (
            df.index.hasnans
            or not df.index.is_monotonic_increasing):
        return False
    if list(df.columns).count("time") == 1:
        # A time column is a clock claim: descending time
        # strings, epoch ints, or a stale column disagreeing
        # with the index make every time-reading consumer
        # (asof bias, session) read a different bar than the
        # prices belong to — lookahead/stale by construction.
        raw_time = df["time"]
        if pd.api.types.is_datetime64_any_dtype(raw_time):
            # perf16: asi8 checks, no DatetimeIndex rebuild —
            # identical verdicts (NaT is iNaT, duplicates stay
            # readable, aware asi8 is already UTC-based).
            asi8 = raw_time.array.asi8
            tz = getattr(raw_time.dtype, "tz", None)
        elif pd.api.types.is_numeric_dtype(raw_time) \
                or pd.api.types.is_bool_dtype(raw_time):
            return False
        else:
            try:
                times = pd.DatetimeIndex(pd.to_datetime(
                    raw_time, utc=True, errors="raise"))
            except (TypeError, ValueError, OverflowError):
                return False
            asi8, tz = times.asi8, times.tz
        if len(asi8) and ((asi8 == _INAT).any()
                          or (asi8[1:] < asi8[:-1]).any()):
            return False
        # Same tz-awareness: the two clocks must name the
        # same bars.  Mixed awareness keeps the monotonic
        # check only (wall-clock vs UTC frames are a
        # producer convention, not a disagreement proof).
        if isinstance(df.index, pd.DatetimeIndex) and len(df) \
                and (tz is None) == (df.index.tz is None) \
                and not (asi8 == df.index.asi8).all():
            return False
    if len(df) == 0:
        return True
    try:
        o = df["open"].to_numpy(dtype=float)
        h = df["high"].to_numpy(dtype=float)
        lo = df["low"].to_numpy(dtype=float)
        c = df["close"].to_numpy(dtype=float)
    except (TypeError, ValueError, OverflowError):
        return False
    if not all(math.isfinite(float(x.max()))
               and math.isfinite(float(x.min()))
               for x in (o, h, lo, c)):
        return False
    tol = 1e-6 * h
    return bool(
        (o > 0).all() and (h > 0).all() and (lo > 0).all()
        and (c > 0).all()
        and (h >= lo - tol).all()
        and (o >= lo - tol).all() and (o <= h + tol).all()
        and (c >= lo - tol).all() and (c <= h + tol).all())


@dataclass
class EngineContext:
    """Everything a playbook or the engine may read.  Built once per
    run; states are the featurized MarketState list (reader fields are
    identical to plain reads — FeatureEngine.attach only ADDS)."""

    df: pd.DataFrame
    states: list[MarketState]
    years: float
    instrument: str = "GC=F"

    def __post_init__(self) -> None:
        # The live MT5 runner adopts the broker's resolved symbol
        # (XAUUSD -> XAUUSDm on Exness) for orders; that spelling
        # must not leak into validated-universe checks.  Canonicalize
        # once here so EVERY construction path (live signal path,
        # QM scans, batch/backtest) is immune.
        self.instrument = canonical_instrument(self.instrument)
        # Degenerate context fields are absent, never fabricated
        # and never a crash in a playbook scan: a non-frame df
        # reads as no bars, junk states as no states, and
        # years/balance fall back to their neutral defaults
        # (book_metrics / sizing read them directly).
        if not sound_ohlc_frame(self.df):
            # Missing OHLC columns or bool/text/object prices:
            # corrupt frame reads as no bars (playbooks scanning
            # it raised KeyError/ValueError into containment).
            # OHLC columns stay present so column-first scans
            # read empty instead of KeyError.
            self.df = pd.DataFrame(
                {col: pd.Series(dtype=float)
                 for col in ("open", "high", "low", "close")})
        else:
            # Own the frame: caller mutation after construction
            # (appended future bars, rewritten closes) must not
            # rewrite the validated chart under the playbooks.
            self.df = self.df.copy(deep=True)
        if type(self.states) in (list, tuple):
            self.states = list(self.states)
        else:
            self.states = []
        years = _finite_number(self.years)
        self.years = years if years is not None and years >= 0 else 0.0
        balance = _positive_price(self.start_balance)
        self.start_balance = balance if balance is not None else 10_000.0
        if self.trap_features is not None:
            self.trap_features = (
                self.trap_features.copy(deep=True)
                if type(self.trap_features) is pd.DataFrame
                else None)
    start_balance: float = 10_000.0
    forecast_table: object = None  # ForecastTable | None — the quality
    # dial: horizon agreement earns a confluence bonus / sizing input,
    # NEVER a veto (see confluence.forecast_bonuses)
    trap_features: pd.DataFrame | None = None  # GOD-CE salvage trap
    # intelligence (goldenswing.features.traps): 18 boolean columns
    # aligned to df by position.  Lazily computed + cached by
    # confluence.ensure_trap_features on first use; the trap-boost
    # bonus reads it (signal-bar convention).


@dataclass
class Candidate:
    """One tradable setup from one playbook, pre-simulated.

    ``outcome`` carries the playbook's own entry/exit machinery —
    opaque to the engine.  ``base_score`` is the playbook's own quality
    score (detector score for the anchor; documented placeholder for
    sleeves until OOS calibrates them).  ``thesis`` is the full
    trader-style reasoning, logged verbatim to the journal.
    """

    playbook: str
    outcome: Outcome
    base_score: float
    thesis: str
    context: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        # A NaN/inf base_score poisons every ranking comparison
        # downstream (NaN sorts nowhere); corrupt reads as 0.
        score = _finite_number(self.base_score)
        self.base_score = score if score is not None else 0.0
        # Plain content only: a str subclass whose __eq__/__ne__
        # answer for another playbook is an alias, and caller
        # mutation of the context dict after emission must not
        # rewrite the candidate's setup facts.
        self.playbook = str.__str__(self.playbook) \
            if isinstance(self.playbook, str) else ""
        self.thesis = str.__str__(self.thesis) \
            if isinstance(self.thesis, str) else ""
        self.context = _plain_copy(self.context) \
            if isinstance(self.context, dict) else {}

    # Properties are total: a junk outcome reads as absent
    # (-1 / 0), never an AttributeError into the ranking path.
    @property
    def signal_index(self) -> int:
        idx = _exact_bar_index(getattr(
            getattr(self.outcome, "signal", None), "index", None))
        return idx if idx is not None else -1

    @property
    def direction(self) -> int:
        return _exact_direction(
            getattr(getattr(self.outcome, "signal", None),
                    "direction", None))

    @property
    def entry_index(self) -> int:
        idx = _exact_bar_index(
            getattr(self.outcome, "entry_index", None))
        return idx if idx is not None else -1

    @property
    def exit_index(self) -> int:
        idx = _exact_bar_index(
            getattr(self.outcome, "exit_index", None))
        return idx if idx is not None else -1

    @property
    def r_net(self) -> float:
        r = _finite_number(getattr(self.outcome, "r_net", None))
        return r if r is not None else 0.0


def _exact_bar_index(value) -> int | None:
    if type(value) not in _EXACT_INTS:
        return None
    out = int(value)
    return out if 0 <= out <= 10 ** 7 else None


def _sound_signal(sig, max_index: int) -> bool:
    """A signal a playbook may emit: exact side, causal index
    (never future), readable kind/score, and geometry that does
    not contradict itself (wrong-side stop / target behind /
    NaN prices are corrupt, never a trade).  Unset geometry
    (entry_ref/invalidation 0.0, no targets) stays readable —
    older producers predate those fields."""
    if sig is None or isinstance(sig, (str, bytes, dict, list)):
        return False
    direction = _exact_direction(getattr(sig, "direction", None))
    idx = _exact_bar_index(getattr(sig, "index", None))
    if direction == 0 or idx is None or idx > max_index:
        return False
    kind = getattr(sig, "kind", None)
    if kind is not None and not (type(kind) is str and kind):
        return False
    score = getattr(sig, "score", None)
    if score is not None and _finite_number(score) is None:
        return False
    entry = getattr(sig, "entry_ref", None)
    stop = getattr(sig, "invalidation", None)
    for value in (entry, stop):
        # Exact unset only: a float subclass whose __ne__
        # answers False to 0 read as unset geometry and
        # skipped every geometry check.
        if value is not None and not (
                type(value) in _EXACT_NUMBERS
                and float(value) == 0.0) \
                and _positive_price(value) is None:
            return False
    entry_f = _positive_price(entry)
    stop_f = _positive_price(stop)
    if entry_f is not None and stop_f is not None:
        risk = (entry_f - stop_f) * direction
        # Epsilon/overflow risk is degenerate geometry: sizing
        # divides by it (signal_sanity's floor, at emission).
        if not math.isfinite(risk) or risk <= entry_f * 1e-9:
            return False
    targets = getattr(sig, "targets", None)
    if targets is not None:
        if type(targets) not in (list, tuple):
            return False
        prices = [_positive_price(t) for t in targets]
        if any(t is None for t in prices):
            return False
        if prices and entry_f is not None:
            dist = (prices[0] - entry_f) * direction
            if not math.isfinite(dist) \
                    or dist <= entry_f * 1e-9:
                return False
    return True


def _sound_candidate(cand, playbook_name, n_bars: int) -> bool:
    """A candidate the engine may rank: this playbook's own
    (a forged/alias name routes orders and kill-switches to
    another playbook), causal signal, ordered indices, finite
    R, sound signal geometry."""
    if not isinstance(cand, Candidate):
        return False
    if type(playbook_name) is not str \
            or type(cand.playbook) is not str \
            or cand.playbook != playbook_name:
        return False
    outcome = cand.outcome
    if outcome is None:
        return False
    if not _sound_signal(getattr(outcome, "signal", None),
                         max(n_bars - 1, -1)):
        return False
    entry_i = _exact_bar_index(getattr(outcome, "entry_index", None))
    exit_i = _exact_bar_index(getattr(outcome, "exit_index", None))
    if entry_i is None or exit_i is None \
            or entry_i < cand.signal_index or exit_i < entry_i:
        return False
    return _finite_number(
        getattr(outcome, "r_net", None)) is not None


def _filter_emitted(self, out, keep, key):
    """Drop junk/forged/future/duplicate emissions, journalled
    via last_error — never silently, never into the book."""
    kept, seen, dropped = [], set(), 0
    try:
        items = list(out)
    except Exception:  # noqa: BLE001 - evil iterator is junk
        self.last_error = "dropped emission list (unreadable)"
        return []
    for item in items:
        try:
            if not keep(item):
                dropped += 1
                continue
            k = key(item)
        except Exception:  # noqa: BLE001 - evil attrs are junk
            dropped += 1
            continue
        if k in seen:
            dropped += 1
            continue
        seen.add(k)
        kept.append(item)
    if dropped:
        self.last_error = (
            f"dropped {dropped} junk/forged/future/duplicate "
            f"emission(s)")
    return kept


def _wrap_candidates(fn):
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        # Arity/kwarg mismatch stays a TypeError (callers fall
        # back on it); exit_mode/cost kwargs reach the body.
        # Only body errors fail closed (battery12: the fixed
        # (self, ctx) wrapper broke every exit_mode playbook).
        bound = signature.bind(self, *args, **kwargs)
        if not isinstance(bound.arguments.get("ctx"),
                          EngineContext):
            return []
        try:
            out = fn(self, *args, **kwargs)
        except (TypeError, ValueError):
            # Caller errors (unknown exit_mode, degenerate
            # cost/reference) raise by contract — swallowing
            # them read as an honest no-signal (battery12).
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed
            self.last_error = f"{type(exc).__name__}: {exc}"
            return []
        if type(out) is not list:
            # A list subclass can lie per iteration (yield the
            # checked item, then another); producers return
            # plain lists.
            self.last_error = "candidates() returned no plain list"
            return []
        if type(getattr(self, "name", None)) is not str:
            self.last_error = "playbook name is not exact text"
            return []
        ctx = bound.arguments.get("ctx")
        try:
            n_bars = len(ctx.df)
        except Exception:  # noqa: BLE001 - degenerate frame
            # df=None/junk: the body may still have emitted,
            # but no emission can be checked against a frame
            # that has no length — fail closed, never crash
            # in the wrapper after the body returned [].
            self.last_error = "degenerate ctx.df: no length"
            return []
        return _filter_emitted(
            self, out,
            lambda c: _sound_candidate(c, self.name, n_bars),
            lambda c: (c.signal_index, c.direction,
                       _positive_price(getattr(
                           c.outcome.signal, "entry_ref", None)),
                       _positive_price(getattr(
                           c.outcome.signal, "invalidation", None)),
                       tuple(_positive_price(t) for t in
                             (getattr(c.outcome.signal, "targets",
                                      None) or ()))))
    return wrapper


def _wrap_live_signal(fn):
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        bound = signature.bind(self, *args, **kwargs)
        bound.apply_defaults()
        if _exact_bar_index(bound.arguments.get("t")) is None:
            return []
        states = bound.arguments.get("states")
        bound.arguments["states"] = list(states) \
            if type(states) in (list, tuple) else []
        df = bound.arguments.get("df")
        if df is not None and not sound_ohlc_frame(df):
            return []
        try:
            out = fn(*bound.args, **bound.kwargs)
        except (TypeError, ValueError):
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed
            self.last_error = f"{type(exc).__name__}: {exc}"
            return []
        if type(out) is not list:
            self.last_error = "live_signal() returned no plain list"
            return []
        t = bound.arguments.get("t")
        return _filter_emitted(
            self, out,
            lambda sig: _sound_signal(sig, t),
            lambda sig: (_exact_bar_index(sig.index),
                         _exact_direction(sig.direction),
                         _positive_price(
                             getattr(sig, "entry_ref", None)),
                         _positive_price(
                             getattr(sig, "invalidation", None))))
    return wrapper


def _wrap_import_state(fn):
    @functools.wraps(fn)
    def wrapper(self, state):
        state = _plain_copy(state) if isinstance(state, dict) else {}
        try:
            fn(self, state)
        except Exception as exc:  # noqa: BLE001 - corrupt state
            # A corrupt persisted state resets the machine; it
            # never bricks warm-resume startup (play3 lane).
            self.last_error = (
                f"import_state reset: {type(exc).__name__}: {exc}")
            try:
                fn(self, {})
            except Exception as reset_exc:  # noqa: BLE001
                self.last_error += (
                    f"; reset also failed: "
                    f"{type(reset_exc).__name__}: {reset_exc}")
        processed = getattr(self, "_processed", -1)
        if type(processed) not in _EXACT_INTS \
                or not -1 <= int(processed) <= 10 ** 6:
            self._processed = -1
        else:
            self._processed = int(processed)
    return wrapper


def _wrap_frame_setter(fn):
    """set_frames/set_situation/set_*_frame: junk frames are
    absent (None), never a crash in the threading seam."""
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        # Arity/kwarg mismatch stays a TypeError: callers fall
        # back on it (owner_shape set_frames(m5, h1, h4) vs the
        # earner shape with m15_df/m1_df).  Only body errors
        # fail closed.
        signature.bind(self, *args, **kwargs)

        def clean(value):
            if type(value) is pd.DataFrame:
                # Own the threaded frame: caller mutation after
                # set_frames must not rewrite the chart a
                # playbook already validated.
                return value.copy(deep=True) \
                    if sound_ohlc_frame(value) else None
            if isinstance(value, dict):
                return {_plain_copy(k): clean(v)
                        for k, v in value.items()}
            if type(value) in (list, tuple):
                return [clean(v) for v in value]
            if isinstance(value, str):
                return str.__str__(value)
            if value is None or type(value) in _EXACT_NUMBERS \
                    or type(value) is bool:
                return value
            return None
        try:
            args = tuple(clean(a) for a in args)
            kwargs = {k: clean(v) for k, v in kwargs.items()}
        except Exception as exc:  # noqa: BLE001 - evil container
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None
        try:
            return fn(self, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - fail closed
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None
    return wrapper


def _wrap_check(fn):
    """check_context/check_live_signal are total: a junk or
    alias candidate/signal is refused with a reason, never a
    crash into the gate and never a pass."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            out = fn(self, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - fail closed
            return False, f"context check error: {exc}"
        if type(out) is tuple and len(out) == 2 \
                and type(out[0]) is bool \
                and type(out[1]) is str:
            # Exact types: a tuple subclass flips its verdict
            # between the wrapper's read and the gate's.
            return out
        return False, "context check returned no verdict"
    return wrapper


def _wrap_export_state(fn):
    @functools.wraps(fn)
    def wrapper(self):
        try:
            out = fn(self)
        except Exception as exc:  # noqa: BLE001 - fail closed
            self.last_error = f"{type(exc).__name__}: {exc}"
            return {}
        return _plain_copy(out) if isinstance(out, dict) else {}
    return wrapper


class Playbook(abc.ABC):
    """One entry system.  Subclasses implement :meth:`candidates`.

    REQUIRED CONTEXT (Phase 10 refinement): a real trader only trades
    a setup where it is good and sits out everywhere else.  Each
    playbook therefore declares the context its experiment report
    validated — the session/regime/HTF state and setup gates where it
    is genuinely good ("where I trade").  The confluence engine
    enforces it: a candidate firing outside its playbook's declared
    context is skipped as a ``context-violation`` and journalled as a
    SYSTEM BUG, never traded.  Backtests grade mechanical rules, not
    the trader using them — this contract is the trader's discipline.
    """

    #: machine name, used in the journal and the confluence log
    name: str = "base"
    #: human description of the setup this playbook fishes for
    description: str = ""
    #: True -> candidates may enter the live P&L book.
    #: False -> not live: scored, logged, never in live P&L.
    #: (There is NO shadow tier — owner order 2026-12-10.
    #: Every registered playbook carries live=True; a playbook
    #: is live and trading, or it is being fixed while staying
    #: live.)
    live: bool = False
    #: Regime this playbook may fire in: "trend" (D1 bias != 0),
    #: "range" (D1 flat + defined range), or "both".  Enforced by
    #: ``confluence.ConfluenceEngine.gate_paper_signal`` (paper
    #: path) — a range playbook can never fire in a TREND verdict
    #: and a trend
    #: playbook can never fire in a RANGE verdict.  Default
    #: "trend": every pre-existing playbook is a trend playbook.
    regime_scope: str = "trend"
    #: True -> this playbook fires only when the boundary machine
    #: (``live/range.py`` BoundaryTracker) has CONFIRMED a sweep on
    #: the signal's edge (wick beyond + close inside + M15 BOS
    #: reclaim + FVG).  A wick alone never arms it.  Enforced by
    #: ``confluence.ConfluenceEngine.gate_paper_signal`` (paper
    #: path) against the verdict's ``sweep_confirmed_edges``.
    #: Default False; only the
    #: range edge sweep playbook opts in.
    requires_sweep_confirmation: bool = False
    #: True -> this playbook fires only with a COMPLETE narrative
    #: chain (``live/narrative.py`` ENTRY state at the signal's
    #: direction: HTF zone -> sweep -> displacement -> CHoCH/BOS +
    #: FVG).  A single pattern alone never trades.  Enforced by
    #: ``confluence.ConfluenceEngine.gate_paper_signal`` (gate 0e,
    #: paper path) against the verdict's ``narrative`` state.
    #: Default False;
    #: only the narrative playbook opts in.
    requires_narrative_chain: bool = False
    #: minimum base_score for live-book membership (anchor: 60.0).
    live_threshold: float = 60.0
    #: Where this playbook is genuinely good, in the words of its
    #: experiment report.  :meth:`check_context` enforces the checkable
    #: part; the rest is the documented scope (market, timeframe,
    #: sessions) for anyone porting the playbook elsewhere.
    context_description: str = ""
    #: Session scope — a FIRST-CLASS playbook property.  "any" means
    #: session-agnostic (the works-always core); otherwise the single
    #: session name the playbook may fire in ("asia" | "london" |
    #: "overlap" | "newyork" | "off").  The engine never lets a
    #: session-scoped playbook fire outside its session, and its
    #: backtest is judged on its session only.
    session_scope: str = "any"
    #: The playbook's hunting ground, DERIVED FROM ITS MEASURED CONTEXT
    #: MAP (goldenswing/contextmap.py) — data, not prose.  ``excluded``
    #: cells never fire; ``bonuses`` reward proven cells.  Derived by
    #: scripts/measure_context_maps.py; the derivation rules live in
    #: contextmap.derive_hunting_ground.
    hunting_ground: HuntingGround = HuntingGround()

    def __init_subclass__(cls, **kwargs) -> None:
        """Total seams for every playbook (play3 lane): degenerate
        ctx/frames/state/config reads as absent — fail closed
        with ``last_error`` evidence, never a crash into the
        runner and never a fabricated candidate/signal.  Only
        methods defined on the subclass itself are wrapped, so
        inheritance never double-wraps."""
        super().__init_subclass__(**kwargs)
        if "candidates" in cls.__dict__:
            cls.candidates = _wrap_candidates(cls.__dict__[
                "candidates"])
        if "live_signal" in cls.__dict__:
            cls.live_signal = _wrap_live_signal(cls.__dict__[
                "live_signal"])
        if "import_state" in cls.__dict__:
            cls.import_state = _wrap_import_state(cls.__dict__[
                "import_state"])
        for check_name in ("check_context", "check_live_signal"):
            if check_name in cls.__dict__:
                setattr(cls, check_name,
                        _wrap_check(cls.__dict__[check_name]))
        if "export_state" in cls.__dict__:
            cls.export_state = _wrap_export_state(
                cls.__dict__["export_state"])
        for name, fn in list(cls.__dict__.items()):
            if name.startswith("set_") and callable(fn):
                setattr(cls, name, _wrap_frame_setter(fn))

    @abc.abstractmethod
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        """Scan and simulate.  Every returned candidate is a complete,
        causal, pre-simulated trade — the engine only ranks and books."""
        raise NotImplementedError

    def describe_context(self) -> str:
        """Human-readable required context, from the experiment report."""
        return str.__str__(self.context_description) \
            if isinstance(self.context_description, str) else ""

    def check_context(self, candidate: Candidate,
                      ctx: EngineContext) -> tuple[bool, str]:
        """Is this candidate inside the playbook's declared required
        context?  Returns ``(True, "")`` or ``(False, reason)``.

        Delegates to :meth:`check_live_signal` — one gate
        implementation for the batch and live paths.  The checks must
        be INDEPENDENT re-verifications of the validated context: loose
        enough that no legitimately scanned candidate can fail them
        (the confluence canary proves this), strict enough to catch a
        scanner regression as a system bug instead of a trade.

        The live loop calls :meth:`check_live_signal` directly, which
        shares the same gates without needing a pre-simulated outcome.
        """
        if not isinstance(candidate, Candidate) \
                or type(candidate.playbook) is not str \
                or type(self.name) is not str \
                or candidate.playbook != self.name \
                or candidate.outcome is None \
                or _exact_direction(getattr(
                    getattr(candidate.outcome, "signal", None),
                    "direction", None)) == 0:
            return False, "candidate is not this playbook's own"
        if not isinstance(ctx, EngineContext):
            return False, "no engine context"
        return self.check_live_signal(candidate.outcome.signal, ctx,
                                      candidate.context)

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        """Required-context check for a live (un-simulated) signal.

        ``signal`` is the GoldenSignal-like; ``context`` carries the
        playbook-specific setup facts the batch path keeps on
        ``Candidate.context`` (may be None for playbooks whose gates
        need only the signal and chart state).  Playbooks whose batch
        :meth:`check_context` needs candidate fields override this to
        share the gate logic.
        """
        return True, ""

    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental signal check at closed bar ``t`` for the live loop.

        Unlike :meth:`candidates`, this does NOT pre-simulate — the
        live executor manages the position with the playbook's exit
        policy.  ``df`` is the loop's bar frame (needed by playbooks
        whose trigger needs OHLC, e.g. resting-limit fills); playbooks
        that only need chart state ignore it.  Returns a (possibly
        empty) list of signals — most playbooks emit at most one per
        bar, but a resting-limit sleeve can fill several setups on the
        same bar.  Must be causal: only bars ``<= t`` may inform the
        result.  Default []: the playbook doesn't support live
        incremental mode yet.
        """
        return []

    def export_state(self) -> dict:
        """Working state for warm resume (pending setups, cursors).
        Default: stateless.  Playbooks with cross-bar working state
        (e.g. resting-limit orders) override both this and
        :meth:`import_state`."""
        return {}

    def import_state(self, state: dict) -> None:
        """Restore working state after a restart.  Default: no-op."""
        return

    # --------------------------------------------- trigger-aware boundary
    # Trigger direction is IMMUTABLE authority.  A playbook never
    # re-decides direction: it inherits the trigger direction and
    # validates only its own tactical pattern, location, score,
    # invalidation and costs at that direction.  A tactical pattern
    # that fires the other way is ``pattern_absent`` for this trigger
    # (the trigger did not fire that way), NEVER a
    # ``direction_mismatch`` rejection — that string must not appear
    # on this path.  TTL / invalidation / zone-exit stay with the
    # trigger; the playbook never extends them.
    def _tactical_pattern(self, bars, direction: int,
                          trigger_ctx: dict) -> dict | None:
        """Playbook-specific tactical pattern at ``direction``.

        Return a dict with at least ``score``, ``invalidation`` and
        ``costs`` when the playbook's own pattern is present at this
        direction, else None.  Default None: the base playbook has no
        tactical pattern of its own, so ``evaluate`` reports
        ``pattern_absent``.  Subclasses override this hook; they must
        NOT return a direction field that contradicts the trigger —
        ``evaluate`` treats any such result as absent.
        """
        return None

    def evaluate(self, bars, ctx) -> "PlaybookVerdict":
        """Evaluate this playbook for ONE trigger fire.

        ``bars`` is the bar frame (DataFrame or dict of frames);
        ``ctx`` is the trigger context (dict or object carrying
        ``direction`` / ``trigger_direction``, ``zone``,
        ``invalidation``, ``ttl`` / ``ttl_bars``, ``zone_exit``).
        The trigger context is deep-copied per playbook, so one
        playbook can never mutate another's snapshot.

        Total on degenerate input: a junk trigger direction is
        no direction (``pattern_absent`` — never truncated into
        a side, never a raise), and a tactical result that is
        not a dict, or carries a corrupt score / invalidation /
        costs / geometry, is ``invalid`` — never a fabricated
        ``valid`` verdict downstream sizing could trade on.
        """
        name = self.name if type(self.name) is str and self.name \
            else type(self).__name__
        trigger_ctx = snapshot_trigger_context(ctx)
        direction = _exact_direction(trigger_ctx.get("direction"))
        if direction == 0:
            return PlaybookVerdict(
                playbook=name, status="pattern_absent",
                direction=0, score=0.0,
                reason="pattern_absent: no trigger direction",
                trigger_context=trigger_ctx)
        try:
            found = self._tactical_pattern(bars, direction, trigger_ctx)
        except Exception as exc:  # noqa: BLE001 - never breaks trigger
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction, score=0.0,
                reason=f"invalid: tactical pattern error: {exc}",
                trigger_context=trigger_ctx)
        if not found:
            return PlaybookVerdict(
                playbook=name, status="pattern_absent",
                direction=direction, score=0.0,
                reason="pattern_absent",
                trigger_context=trigger_ctx)
        if isinstance(found, dict):
            # Plain facts: a dict/str/float subclass lies per
            # read, and the verdict must not alias the tactical
            # result the caller can still mutate.
            found = _plain_copy(found)
        if not isinstance(found, dict):
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction, score=0.0,
                reason="invalid: tactical pattern is not a dict",
                trigger_context=trigger_ctx)
        # A tactical result pointing the other way (or nowhere
        # readable) is absent for this trigger, never a
        # direction_mismatch rejection.
        if "direction" in found and _exact_direction(
                found.get("direction")) != direction:
            return PlaybookVerdict(
                playbook=name, status="pattern_absent",
                direction=direction, score=0.0,
                reason="pattern_absent: tactical pattern not at trigger direction",
                trigger_context=trigger_ctx)
        score = _finite_number(found.get("score", 0.0))
        invalidation = _positive_price(found.get("invalidation"))
        costs = found.get("costs")
        if isinstance(costs, dict):
            costs_ok = all(
                type(k) is str
                and (_finite_number(v) is not None
                     and _finite_number(v) >= 0)
                for k, v in costs.items())
        else:
            cost_value = _finite_number(costs)
            costs_ok = cost_value is not None and cost_value >= 0
        entry = found.get("entry")
        stop = found.get("stop")
        target = found.get("target")
        geometry_ok = True
        for value in (entry, stop, target):
            if value is not None and _positive_price(value) is None:
                geometry_ok = False
        if geometry_ok and entry is not None:
            entry_f = _positive_price(entry)
            # Invalidation/stop sit on the loss side, target ahead:
            # a wrong-side level is corrupt geometry, not a trade.
            if invalidation is not None \
                    and (entry_f - invalidation) * direction <= 0:
                geometry_ok = False
            if stop is not None \
                    and (entry_f - _positive_price(stop)) \
                    * direction <= 0:
                geometry_ok = False
            if target is not None \
                    and (_positive_price(target) - entry_f) \
                    * direction <= 0:
                geometry_ok = False
        if score is None or not 0 <= score <= 100 \
                or invalidation is None \
                or not costs_ok or not geometry_ok:
            # Scores live on the 0-100 contract (registry gate
            # attrs); a 1e308 score overflows every ranking sum.
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction,
                score=score if score is not None
                and 0 <= score <= 100 else 0.0,
                reason="invalid: corrupt score, invalidation, "
                       "costs or geometry",
                trigger_context=trigger_ctx)
        pattern = found.get("pattern", name)
        reason = found.get("reason", "valid")
        return PlaybookVerdict(
            playbook=name, status="valid",
            direction=direction, score=score,
            invalidation=invalidation,
            costs=_plain_copy(costs),
            entry=_positive_price(entry),
            stop=_positive_price(stop),
            target=_positive_price(target),
            pattern=pattern if type(pattern) is str else name,
            location=_plain_copy(found.get("location")),
            reason=reason if type(reason) is str else "valid",
            trigger_context=trigger_ctx)

@dataclass(frozen=True)
class PlaybookVerdict:
    """Result of :meth:`Playbook.evaluate` for one trigger fire.

    ``status`` is ``pattern_absent`` (normal — most triggers have no
    pattern for this playbook), ``valid`` or ``invalid``.  There is
    no ``direction_mismatch`` status on this path by design.
    ``direction`` is always the trigger direction, never re-decided.
    """

    playbook: str
    status: str = "pattern_absent"
    direction: int = 0
    score: float = 0.0
    invalidation: object = None
    costs: object = None
    entry: object = None
    stop: object = None
    target: object = None
    pattern: str = ""
    location: object = None
    reason: str = "pattern_absent"
    trigger_context: dict = field(default_factory=dict)


def _safe_deepcopy(value):
    """Deep-copy, falling back per-value: an uncopyable field
    (a lock, a live handle) rides by reference instead of
    killing the trigger evaluation for every playbook."""
    try:
        return copy.deepcopy(value)
    except Exception:  # noqa: BLE001 - uncopyable, keep reference
        if isinstance(value, dict):
            return {k: _safe_deepcopy(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            copied = [_safe_deepcopy(v) for v in value]
            return copied if isinstance(value, list) else tuple(copied)
        return value


def snapshot_trigger_context(ctx) -> dict:
    """Deep-copy a trigger context so one playbook cannot mutate
    another's snapshot.  Accepts a dict or an object with attributes.
    Normalised keys: ``direction``, ``zone``, ``invalidation``,
    ``ttl_bars``, ``zone_exit``, plus any other trigger fields,
    preserved verbatim.  The direction is normalised to exactly
    +1/-1, else 0 (no direction) — never truncated into a side.
    """
    if ctx is None:
        return {"direction": 0}
    if isinstance(ctx, dict):
        # Plain copy: a dict subclass whose __setitem__ is a
        # no-op ate the normalised direction whole.
        raw = _plain_copy(ctx)
    else:
        raw = {}
        for key in ("direction", "trigger_direction", "zone",
                    "invalidation", "ttl", "ttl_bars", "zone_exit",
                    "timestamp", "bar_index", "session", "killzone",
                    "amd_phase", "trigger_tf", "zone_tf", "bias_tf"):
            try:
                if hasattr(ctx, key):
                    raw[key] = _plain_copy(getattr(ctx, key))
            except Exception:  # noqa: BLE001,S112 - unreadable attr
                continue
        # EngineContext-style objects carry no trigger fields; the
        # caller passes the trigger dict separately in that case.
    out = raw if isinstance(raw, dict) else {}
    if "direction" not in out and "trigger_direction" in out:
        out["direction"] = out.pop("trigger_direction")
    out["direction"] = _exact_direction(out.get("direction"))
    if "ttl_bars" not in out and "ttl" in out:
        out["ttl_bars"] = out["ttl"]
    return out


def _sound_verdict(verdict, name, trigger_direction: int) -> bool:
    """A verdict the desk may rank: exact identity/status, the
    TRIGGER direction (never re-decided), score on the 0-100
    contract, and — when valid — a real invalidation and
    geometry that does not contradict itself.  A forged
    ``valid`` verdict pointing the other way with a NaN score
    sailed through evaluate_all before this check."""
    if not isinstance(verdict, PlaybookVerdict):
        return False
    if type(verdict.playbook) is not str or not verdict.playbook \
            or (name and verdict.playbook != name) \
            or type(verdict.status) is not str \
            or verdict.status not in (
                "pattern_absent", "valid", "invalid") \
            or type(verdict.direction) is not int \
            or verdict.direction != trigger_direction \
            or type(verdict.reason) is not str \
            or type(verdict.pattern) is not str \
            or type(verdict.trigger_context) is not dict:
        return False
    score = _finite_number(verdict.score)
    if score is None or not 0 <= score <= 100:
        return False
    if verdict.status != "valid":
        return True
    invalidation = _positive_price(verdict.invalidation)
    if invalidation is None or trigger_direction == 0:
        return False
    costs = verdict.costs
    if isinstance(costs, dict):
        if not all(type(k) is str
                   and _finite_number(v) is not None
                   and _finite_number(v) >= 0
                   for k, v in costs.items()):
            return False
    else:
        cost = _finite_number(costs)
        if cost is None or cost < 0:
            return False
    entry = _positive_price(verdict.entry)
    for value in (verdict.entry, verdict.stop, verdict.target):
        if value is not None and _positive_price(value) is None:
            return False
    if entry is not None:
        if (entry - invalidation) * trigger_direction <= 0:
            return False
        stop = _positive_price(verdict.stop)
        if stop is not None \
                and (entry - stop) * trigger_direction <= 0:
            return False
        target = _positive_price(verdict.target)
        if target is not None \
                and (target - entry) * trigger_direction <= 0:
            return False
    return True


def evaluate_all_playbooks(playbooks, bars, ctx) -> list[PlaybookVerdict]:
    """Evaluate EVERY playbook exactly once per trigger fire.

    Each playbook gets its own deep-copied trigger snapshot, so
    evaluation order cannot leak state between playbooks.  A
    playbook that raises — or is not a playbook at all — is
    reported ``invalid``, never allowed to abort the remaining
    playbooks.  A junk roster (None / text / a dict) evaluates
    nobody rather than iterating its characters/keys as
    playbooks.
    """
    if playbooks is None or isinstance(
            playbooks, (str, bytes, dict)):
        return []
    try:
        roster = list(playbooks)
    except Exception:  # noqa: BLE001 - evil roster iterates nobody
        return []
    trigger_direction = _exact_direction(
        snapshot_trigger_context(ctx).get("direction"))
    verdicts: list[PlaybookVerdict] = []
    seen_ids: set = set()
    seen_names: set = set()
    for pb in roster:
        # One playbook, one vote: the same instance listed
        # twice — or two instances of one named playbook —
        # double-counts its vote in every ranking sum.
        name = getattr(pb, "name", None)
        name = name if type(name) is str and name else None
        if id(pb) in seen_ids or (name and name in seen_names):
            continue
        seen_ids.add(id(pb))
        if name:
            seen_names.add(name)
        try:
            verdict = pb.evaluate(bars, ctx)
            if not _sound_verdict(verdict, name,
                                  trigger_direction):
                raise ValueError(
                    f"evaluate returned no verdict: {verdict!r}")
            verdicts.append(verdict)
        except Exception as exc:  # noqa: BLE001 - one bad playbook
            verdicts.append(PlaybookVerdict(
                playbook=name or type(pb).__name__,
                status="invalid", direction=_exact_direction(
                    snapshot_trigger_context(ctx).get("direction")),
                score=0.0,
                reason=f"invalid: evaluate error: {exc}",
                trigger_context=snapshot_trigger_context(ctx)))
    return verdicts
