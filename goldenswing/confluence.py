"""The confluence engine (Phase 9) — the trader's desk.

One AWARE system, multiple entry playbooks.  Each bar the engine:

1. collects candidates from every playbook (each pre-simulated with
   the exact machinery it was validated with — the engine never
   re-simulates and never edits an outcome);
2. ranks them by confluence: playbook base score + context bonuses
   measured by the mining program (AOC backing, divergence presence,
   imbalance-magnet proximity, killzone, HTF bias alignment);
3. takes the best available setup into the live book — one position at
   a time, risk as the final gate;
4. journals everything like a trader's log: what fired, what was
   skipped and why, the full thesis behind every fill.

Live vs shadow: only playbooks with ``live=True`` may enter the live
P&L book; shadow playbooks are scored, logged and graded in their own
paper books.  Which playbooks are live is the owner's decision
(directive 2026-10-22): backtests map where a setup historically
worked — evidence, never a promotion gate.  Forward live-demo
performance is the verdict (see playbooks/common.py).
"""
from __future__ import annotations

import math
import numbers
from dataclasses import dataclass, field

from .backtest.harness import Outcome, book_metrics
from .contextmap import context_levels
from .execution.learning import TradeJournal
from .execution.risk import GuardDecision, RiskGuards
from .features import gating
from .playbooks.base import Candidate, EngineContext, Playbook


def _finite(value, default=None):
    """Finite exact number or ``default``.  Strings/bools are
    corrupt reads, never coerced ("99" is not a rank, True is
    not a score).  Numpy scalars are numbers.Real and pass."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return default
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return out if math.isfinite(out) else default


def _get(obj, name, default=None):
    """getattr that never raises: a forged object whose
    property raises is absent evidence, never a crash into
    scoring/gating (judge5a)."""
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 - forged property
        return default


def _dir(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, numbers.Integral) and int(value) in (1, -1):
        return int(value)
    if isinstance(value, numbers.Real) \
            and float(value) in (1.0, -1.0):
        return int(value)
    return 0


def _index_ok(index, length) -> bool:
    return (isinstance(index, numbers.Integral)
            and not isinstance(index, bool)
            and isinstance(length, numbers.Integral)
            and not isinstance(length, bool)
            and 0 <= int(index) < int(length))


# Sane ranges for config knobs.  A bonus of 1e308 or a
# min_net_tp1_r of -1e308 is a corrupt read that would mint
# score / disable the cost gate; it falls back to the measured
# default, at construction AND at use (mutated cfg included).
_CFG_RANGES = {
    "bonus_aoc": (0.0, 100.0),
    "bonus_divergence": (0.0, 100.0),
    "bonus_magnet": (0.0, 100.0),
    "bonus_forecast_agree": (0.0, 100.0),
    "bonus_trap_boost": (0.0, 100.0),
    "bonus_forecast_single": (0.0, 100.0),
    "magnet_tol_atr": (0.0, 10.0),
    "cost_bps": (0.0, 10000.0),
    "forecast_top_pct": (0.0, 100.0),   # exclusive of 0, see _cfg
    "min_net_tp1_r": (0.0, 100.0),
}


def _cfg(cfg, name: str) -> float:
    """One config value, sanitized at use."""
    lo, hi = _CFG_RANGES[name]
    v = _finite(getattr(cfg, name, None))
    if v is None or v < lo or v > hi \
            or (name == "forecast_top_pct" and v == 0.0):
        return float(ConfluenceConfig.__dataclass_fields__[name].default)
    return v


@dataclass
class ConfluenceConfig:
    """Context bonus sizes.  AOC / divergence / imbalance-magnet /
    trap-boost are independent measured findings (their own experiment
    reports), not context-map dimensions — they stay deliberately small
    next to the playbook base scores.  Session / regime / HTF / phase
    bonuses come from each playbook's MEASURED context map
    (``hunting_ground.bonuses``), never from priors.  Trap-boost is
    additionally playbook-gated (``trap_bonuses``): only the playbooks
    it was measured on earn it."""

    bonus_aoc: float = 4.0          # entry backed by an AOC pivot zone
    bonus_divergence: float = 3.0   # any active RSI divergence (measured:
                                    # presence is real, direction is folklore)
    bonus_magnet: float = 2.0       # unfilled FVG within 0.5 ATR (the
                                    # imbalance magnet is weak but real)
    magnet_tol_atr: float = 0.5
    bonus_forecast_agree: float = 2.0  # 1d AND 3d horizons both rank the
                                    # signal's direction top-decile (the
                                    # measured quality dial: gated kept
                                    # +0.28R vs dropped +0.10R; agreement
                                    # is a bonus/sizing input, NEVER a veto)
    bonus_trap_boost: float = 4.0   # direction-aligned GOD-CE trap boost
                                    # (SFP/beyond-FVG/iFVG) active at the
                                    # signal bar — measured for
                                    # trendline_retest only (see
                                    # experiments/GODCE_SALVAGE.md): boost
                                    # subset +0.574R (n=43) vs +0.248R
                                    # overall; whole book +15.40%→+22.04%,
                                    # PF 1.43→2.16 at the signal-bar
                                    # convention; OOS +14.03%→+20.72%.
                                    # Playbook-gated in trap_bonuses().
    bonus_forecast_single: float = 1.0  # exactly one of 1d/3d top-decile
    forecast_top_pct: float = 10.0      # "top decile" definition
    cost_bps: float = 4.0           # broker-cost gate: round-trip cost in
                                    # basis points of entry price (pine
                                    # GOD-CE costBps default)
    min_net_tp1_r: float = 0.6      # broker-cost gate: TP1's R multiple
                                    # net of the cost term must clear this
                                    # (pine GOD-CE minNetRR default)

    def __post_init__(self):
        # Degenerate config falls back to the measured defaults:
        # a NaN bonus poisoned every score, a NaN/negative
        # cost_bps silently disabled the cost gate, a
        # forecast_top_pct over 100 made every rank agree.
        for name in _CFG_RANGES:
            setattr(self, name, _cfg(self, name))


@dataclass
class ScoredCandidate:
    candidate: Candidate
    confluence: float
    bonuses: list[str] = field(default_factory=list)


_DIVERGENCE_KINDS = frozenset(
    {"bull_reg", "bear_reg", "bull_hid", "bear_hid"})


def _sound_divergence(x, signal_index: int) -> bool:
    """A divergence is evidence only as a real confirmed
    record: known kind, ordered pivots confirmed no later
    than the signal bar, finite prices/RSI.  [None] minted
    +3 before this check."""
    if getattr(x, "kind", None) not in _DIVERGENCE_KINDS:
        return False
    pa, pb_ = getattr(x, "pivot_a", None), getattr(x, "pivot_b", None)
    conf = getattr(x, "confirmed_at", None)
    period = getattr(x, "rsi_period", None)
    if not all(isinstance(v, numbers.Integral)
               and not isinstance(v, bool)
               for v in (pa, pb_, conf, period)):
        return False
    if not (0 <= int(pa) < int(pb_) <= int(conf)
            <= int(signal_index) and int(period) > 0):
        return False
    prices = [_finite(getattr(x, k, None))
              for k in ("price_a", "price_b")]
    rsis = [_finite(getattr(x, k, None)) for k in ("rsi_a", "rsi_b")]
    return (all(v is not None and v > 0 for v in prices)
            and all(v is not None and 0.0 <= v <= 100.0
                    for v in rsis))


def _signal_bonuses(signal_index: int, direction: int, signal,
                    ctx: EngineContext,
                    cfg: ConfluenceConfig) -> tuple[float, list[str]]:
    """Feature bonuses for one signal, from confirmed state at its bar.
    The shared core behind :func:`context_bonuses` (batch) and live
    scoring — one implementation, no divergence."""
    states = getattr(ctx, "states", None)
    if not isinstance(states, (list, tuple)) \
            or not _index_ok(signal_index, len(states)):
        # Negative index wrapped to the LAST state (future
        # bonuses); no state = no bonuses, no crash.
        return 0.0, []
    d = _dir(direction)
    if not d:
        return 0.0, []
    signal_index = int(signal_index)
    s = states[signal_index]
    if s is None:
        return 0.0, []
    fs = getattr(s, "features", None)
    total = 0.0
    notes: list[str] = []

    if fs is not None:
        try:
            aoc = gating.aoc_gate(
                s, fs, d, getattr(signal, "kind", None))
        except Exception:  # noqa: BLE001 - corrupt state = no bonus
            aoc = []
        if isinstance(aoc, (list, tuple)):
            for item in aoc:
                if not (isinstance(item, (list, tuple))
                        and len(item) == 2):
                    continue
                delta, factor = item
                delta = _finite(delta)
                if delta is None or delta <= 0 or delta > 100.0 \
                        or not isinstance(factor, str) or not factor:
                    continue
                _factors = getattr(signal, "factors", None)
                already = isinstance(_factors, (list, tuple)) and any(
                    isinstance(f, str) and "concentration" in f
                    for f in _factors)
                bonus_aoc = _cfg(cfg, "bonus_aoc")
                if already:
                    notes.append("AOC backing already in playbook "
                                 f"score ({factor})")
                else:
                    total += bonus_aoc
                    notes.append(
                        f"+{bonus_aoc:g} AOC backing: {factor}")
                # One backing, one bonus: repeated positive
                # items each re-added +bonus_aoc (judge6c
                # score minting).
                break
        dv = getattr(fs, "divergence", None)
        _divs = getattr(dv, "divergences", None)
        sound = [x for x in _divs
                 if _sound_divergence(x, signal_index)] \
            if isinstance(_divs, (list, tuple)) else []
        if sound:
            kinds = ",".join(sorted({x.kind for x in sound}))
            bonus_div = _cfg(cfg, "bonus_divergence")
            total += bonus_div
            notes.append(f"+{bonus_div:g} divergence present "
                         f"({kinds}) — energy marker, direction ignored")

    atr = _finite(getattr(s, "atr", None))
    if atr is not None and atr > 0:
        entry_ref = _finite(getattr(signal, "entry_ref", None))
        if entry_ref is None or entry_ref <= 0:
            entry_ref = _finite(getattr(s, "close", None))
        _fvgs = getattr(s, "active_fvgs", None)
        tol = _cfg(cfg, "magnet_tol_atr") * atr
        for g in _fvgs if isinstance(_fvgs, (list, tuple)) else []:
            _mid = _finite(getattr(g, "midpoint", None))
            if entry_ref is not None and entry_ref > 0 \
                    and _mid is not None and _mid > 0 \
                    and math.isfinite(tol) \
                    and abs(_mid - entry_ref) <= tol:
                bonus_magnet = _cfg(cfg, "bonus_magnet")
                total += bonus_magnet
                notes.append(
                    f"+{bonus_magnet:g} imbalance magnet: unfilled FVG "
                    f"midline {_mid:.1f} within "
                    f"{_cfg(cfg, 'magnet_tol_atr'):g} ATR")
                break

    return (total if math.isfinite(total) else 0.0), notes


def context_bonuses(cand: Candidate, ctx: EngineContext,
                    cfg: ConfluenceConfig) -> tuple[float, list[str]]:
    """Confluence bonuses for one candidate, from confirmed state at its
    signal bar.  Every bonus is a measured finding, named in the log:

    - AOC backing (+4): recomputed via the aoc gate.  The anchor's
      detector score ALREADY includes it, so it is not re-added there
      (detected from the signal's factors) — only named.
    - Divergence presence (+3): any active divergence marks energy
      (DIVERGENCE.md: aligned ~= opposing, so direction is ignored).
    - Imbalance-magnet proximity (+2): an unfilled FVG midline within
      0.5 ATR of the signal bar (IMBALANCE.md: weak but real magnet).

    Session / regime / HTF / phase bonuses are NOT here — they come
    from each playbook's measured context map (``map_bonuses``), never
    from hand-set priors.
    """
    outcome = _get(cand, "outcome")
    signal = _get(outcome, "signal")
    if signal is None:
        return 0.0, []
    return _signal_bonuses(_get(signal, "index"),
                           _get(signal, "direction"),
                           signal, ctx, cfg)


def _map_bonus_total(pb, ctx, signal_index, direction):
    hg = getattr(pb, "hunting_ground", None)
    bonuses = getattr(hg, "bonuses", None)
    states = getattr(ctx, "states", None)
    if not isinstance(bonuses, dict) or not bonuses \
            or not isinstance(states, (list, tuple)) \
            or not _index_ok(signal_index, len(states)) \
            or not _dir(direction) \
            or states[int(signal_index)] is None:
        return 0.0, []
    try:
        levels = context_levels(states, int(signal_index),
                                _dir(direction))
    except Exception:  # noqa: BLE001 - corrupt state = no bonus
        return 0.0, []
    if not isinstance(levels, dict):
        return 0.0, []
    total = 0.0
    notes: list[str] = []
    seen_dims: set[str] = set()
    # Stored entries, one bonus per dimension: respelled /
    # lying-str duplicate dims each re-added their bonus
    # (judge7c).
    for key, bonus in list(dict.items(bonuses))[:256]:
        if not (isinstance(key, tuple) and len(key) == 2):
            continue
        dim, level = key
        if type(dim) is not str or type(level) is not str \
                or dim in seen_dims:
            continue
        bonus = _finite(bonus)
        if bonus is None or abs(bonus) > 100.0:
            continue
        if dict.get(levels, dim) == level:
            seen_dims.add(dim)
            total += bonus
            notes.append(f"+{bonus:g} proven {dim}={level} (context map)")
    return (total if math.isfinite(total) else 0.0), notes


def map_bonuses(cand: Candidate, pb: Playbook,
                ctx: EngineContext) -> tuple[float, list[str]]:
    """Confluence bonuses from the playbook's MEASURED context map.

    A candidate firing in one of its playbook's proven context cells
    earns the map-derived bonus.  This is where session / regime / HTF /
    phase bonuses come from — data, not priors.
    """
    signal = _get(_get(cand, "outcome"), "signal")
    if signal is None:
        return 0.0, []
    return _map_bonus_total(pb, ctx, _get(signal, "index"),
                            _get(signal, "direction"))


# ------------------------------------------------- GOD-CE trap salvage
# Only the trap-boost survived measurement as a confluence input
# (experiments/GODCE_SALVAGE.md).  The bonus is playbook-gated: it was
# measured for trendline_retest and means nothing elsewhere until
# measured there.

_TRAP_BOOST_PLAYBOOKS = frozenset({"trendline_retest"})


def ensure_trap_features(ctx: EngineContext):
    """The GOD-CE trap-intelligence frame for ``ctx.df``, computed once
    and cached on the context.  The state machines are causal
    (backward-looking), so the frame is valid for both batch scoring
    and live signals on the same history."""
    tf = getattr(ctx, "trap_features", None)
    if tf is None:
        from goldenswing.features.traps import compute_trap_features
        tf = compute_trap_features(ctx.df)
        ctx.trap_features = tf
    return tf


def trap_bonuses(signal_index: int, direction: int, pb_name: str,
                 ctx: EngineContext,
                 cfg: ConfluenceConfig) -> tuple[float, list[str]]:
    """GOD-CE trap-boost bonus — playbook-gated, signal-bar convention.

    A candidate whose direction-aligned trap boost (SFP / beyond-FVG
    reclaim / iFVG test, ``trap_boost_long`` / ``trap_boost_short``) is
    active at the signal bar earns ``cfg.bonus_trap_boost``.  Measured
    for ``trendline_retest`` only (GODCE_SALVAGE.md): boost subset
    +0.574R (n=43) vs +0.248R overall; whole book +15.40%→+22.04%,
    PF 1.43→2.16; OOS +14.03%→+20.72% (21 trades, PF 3.09).
    """
    notes: list[str] = []
    if not isinstance(pb_name, str) \
            or pb_name not in _TRAP_BOOST_PLAYBOOKS:
        return 0.0, notes
    try:
        tf = ensure_trap_features(ctx)
    except Exception:  # noqa: BLE001
        return 0.0, notes  # trap frame unavailable: no bonus, no crash
    try:
        n_rows = len(tf)
    except Exception:  # noqa: BLE001
        return 0.0, notes
    if not _index_ok(signal_index, n_rows) or not _dir(direction):
        return 0.0, notes
    try:
        row = tf.iloc[int(signal_index)]
    except Exception:  # noqa: BLE001
        return 0.0, notes
    col = ("trap_boost_long" if _dir(direction) > 0
           else "trap_boost_short")
    try:
        _val = row[col]
    except Exception:  # noqa: BLE001 - missing trap column = no bonus
        return 0.0, notes
    # Exact True (incl. numpy bool from a bool column) or exact
    # numeric 1; "true"/2/NaN are corrupt reads, not a boost.
    is_boost = (_val is True
                or (type(_val).__name__ == "bool_" and bool(_val))
                or _finite(_val) == 1.0)
    if is_boost:
        bonus = _cfg(cfg, "bonus_trap_boost")
        return bonus, [
            f"+{bonus:g} trap-boost alignment "
            f"({col} active at signal bar — GODCE_SALVAGE measured)"]
    return 0.0, notes


# horizons (in bars) that carry the measured signal: 1d and 3d.
_FORECAST_HORIZONS = (24, 72)


def forecast_agreement(signal_index: int, direction: int, table,
                       top_pct: float = 10.0) -> tuple[int, list[str]]:
    """How many of the measured horizons (1d, 3d) rank the signal's
    direction in their top ``top_pct`` — 0, 1 or 2.

    Returns (n_agree, notes).  Pure read of the rank table; a missing
    horizon or a NaN rank simply doesn't count.  This is the quality
    dial, not a gate: disagreement changes nothing.
    """
    notes: list[str] = []
    scores = _get(table, "scores")
    if not isinstance(scores, dict) or not _dir(direction) \
            or not isinstance(signal_index, numbers.Integral) \
            or isinstance(signal_index, bool) or signal_index < 0:
        return 0, []
    top_pct = _finite(top_pct)
    if top_pct is None or not 0 < top_pct <= 100:
        return 0, []
    n = 0
    seen_horizons: set[int] = set()
    seen_tags: set = set()
    # Stored entries only, exact-int horizon keys: a lying
    # dict's get() / a 24.0 respelled key minted horizons
    # the table never held (judge7c).
    stored = {k: v for k, v in list(dict.items(scores))[:64]
              if type(k) is int}
    for h in _FORECAST_HORIZONS:
        hs = stored.get(h)
        if hs is None or id(hs) in seen_horizons:
            # The same horizon object aliased under both
            # 24 and 72 counted as 1d+3d agreement (judge6c).
            continue
        seen_horizons.add(id(hs))
        _declared = _get(hs, "horizon", None)
        if _declared is not None and (
                type(_declared) is not int
                or _declared != h):
            continue  # a 1d table relabelled as 3d
        _tag = _get(hs, "tag", None)
        if isinstance(_tag, str) and _tag.strip():
            # Compact canonical identity: zero-width / space /
            # case / Cyrillic-homoglyph respellings of one
            # forecaster tag are one voice (judge8c, beyond
            # judge7c's strip/lower).
            import unicodedata
            _tag_text = unicodedata.normalize(
                "NFKC", str.__str__(_tag)).casefold()
            _confusable = {
                "\u0430": "a", "\u0435": "e", "\u043e": "o",
                "\u0440": "p", "\u0441": "c", "\u0445": "x",
                "\u0443": "y", "\u0455": "s", "\u0456": "i",
                "\u0458": "j", "\u04bb": "h"}
            _tag_key = "".join(
                _confusable.get(c, c) for c in _tag_text
                if c.isalnum()
                and unicodedata.category(c) not in ("Cf", "Mn"))
            if _tag_key in seen_tags:
                # Distinct wrappers, one forecaster tag:
                # one voice, not 1d+3d agreement (judge7c).
                continue
            seen_tags.add(_tag_key)
        try:
            rank = hs.rank(_dir(direction), int(signal_index))
        except Exception:  # noqa: BLE001,S112 - unmeasured horizon
            continue
        rank = _finite(rank)
        if rank is not None and 0.0 <= rank <= 100.0 \
                and rank >= 100.0 - top_pct:
            n += 1
            tag = _get(hs, "tag", h)
            if isinstance(tag, str):
                tag = tag[:64]
            elif not isinstance(tag, int) \
                    or isinstance(tag, bool) \
                    or abs(tag) > 10 ** 9:
                # A huge-int tag crashed the note's f-string
                # on the int->str digit limit (judge5a).
                tag = h
            notes.append(f"forecaster {tag} rank top "
                         f"{max(1.0, 100.0 - rank):.0f}%")
    return n, notes


def forecast_bonuses(signal_index: int, direction: int, table,
                     cfg: ConfluenceConfig) -> tuple[float, list[str]]:
    """Confluence bonus from forecaster horizon agreement.

    Agreement (both 1d and 3d top-decile) earns ``bonus_forecast_agree``;
    a single horizon earns ``bonus_forecast_single``; disagreement earns
    nothing and — critically — blocks nothing.  The forecaster is a
    quality dial: the gate test measured kept +0.28R vs dropped +0.10R,
    so agreement nudges score and size, never vetoes.
    """
    if table is None:
        return 0.0, []
    n, notes = forecast_agreement(signal_index, direction, table,
                                  _cfg(cfg, "forecast_top_pct"))
    if n >= 2:
        bonus = _cfg(cfg, "bonus_forecast_agree")
        return bonus, \
            [f"+{bonus:g} forecaster 1d+3d agreement: "
             + ", ".join(notes)]
    if n == 1:
        bonus = _cfg(cfg, "bonus_forecast_single")
        return bonus, \
            [f"+{bonus:g} forecaster single horizon: "
             + ", ".join(notes)]
    return 0.0, []


def cost_gate_ok(signal, entry_price: float, cfg: ConfluenceConfig,
                 playbook: str | None = None,
                 spread_px: float | None = None) -> tuple[bool, str]:
    """Broker-cost entry filter — pine-faithful port of the GOD-CE cost
    gate (``godce/engine.py``, from GOD-CE-SLIM.pine §entries), lifted
    from the engine's fixed TP1 to any candidate's own targets.

    The pine blocks an entry when::

        cost_px = close * costBps / 10000
        risk    = planned stop distance in price
        NOT (risk >= 2 * cost_px
             AND tp1RR - cost_px / risk >= minNetRR)

    This port keeps the two legs and the defaults (``cost_bps=4.0``,
    ``min_net_tp1_r=0.6``, ``tp1RR=1.5``) but generalises the planned
    TP1:

    - ``tp1_r`` is the nearest of ``signal.targets`` lying AHEAD of the
      entry in the trade direction (``(tp1 - entry) * direction / risk``).
    - Fallback when no target lies ahead: ``fvg_midline`` → 2.0 (its
      validated fixed-2R exit — the exit IS the plan there), anything
      else → 1.5 (the pine's configured ``tp1RR`` default).  The
      fallback is documented in the reason string whenever it decides
      the outcome.

    ``playbook`` is only the fallback disambiguator; when omitted the
    fvg_midline sleeve is detected from ``signal.kind`` (``"choch_fvg"``
    in the kind).  ``spread_px`` (live tick spread, price units)
    overrides the ``cost_bps`` estimate: the spread IS the one-way
    cost on a zero-commission account, and the two legs already
    double it for the round trip.  Only an ABSENT spread (None)
    falls back to ``cost_bps``; a supplied corrupt spread
    (NaN/inf/<=0/str/bool) fails closed — falling back to the
    estimate on a corrupt live read fabricated a pass.

    The gate NEVER raises: missing/non-finite entry
    price, missing invalidation, or ``risk <= 0`` all fail closed with
    a named reason.
    """
    entry = _finite(entry_price)
    if entry is None or entry <= 0:
        return False, "no-entry-price: entry price not a positive number"

    inv = _finite(_get(signal, "invalidation"))
    if inv is None or inv <= 0:
        return False, "no-invalidation: signal.invalidation missing"

    raw_direction = _get(signal, "direction", 0)
    d = _dir(raw_direction)
    if not d:
        return False, ("no-direction: direction is not +1/-1")

    # Re-sanitize at use: a mutated cfg must not disable the
    # gate (NaN cost made every comparison False = pass).
    cost_bps = _cfg(cfg, "cost_bps")
    min_net = _cfg(cfg, "min_net_tp1_r")
    cost_px = entry * cost_bps / 10000.0
    cost_src = f"cost_bps={cost_bps:g}"
    if spread_px is not None:
        spread = _finite(spread_px)
        if spread is None or spread <= 0:
            return False, ("corrupt-spread: supplied live spread "
                           "is not a positive finite "
                           "number — gate closed, no estimate fallback")
        cost_px = spread
        cost_src = f"live-spread={spread:.2f}"
    if not math.isfinite(cost_px):
        return False, "corrupt-cost: cost term is not finite"
    risk = abs(entry - inv)
    if risk <= entry * 1e-5:
        # Epsilon risk passed with an epsilon spread: a
        # stop inside quote noise is no stop (judge6c).
        return False, ("risk<=0: entry sits on / epsilon-close "
                       "to the invalidation")
    if (entry - inv) * d < 0:
        return False, ("invalidation-wrong-side: stop is not on "
                       "the loss side of entry")

    # Leg 1 — the stop must be wide enough that round-trip cost does
    # not dominate the trade (pine: p_risk >= 2 * cost_px).
    if risk < 2.0 * cost_px:
        return False, (
            f"risk-too-small: risk {risk:.2f} < 2×cost "
            f"{2.0 * cost_px:.2f} ({cost_src})")

    # Planned TP1 in R, from the signal's own liquidity pools ahead.
    targets = _get(signal, "targets")
    if not isinstance(targets, (list, tuple)):
        targets = []
    elif len(targets) > 1000:
        # An oversized target list is corrupt: scanning a
        # prefix could miss the nearer target and pass the
        # gate on a farther one (judge5a).
        return False, "corrupt-targets: oversized target list"
    # Every declared target must be a readable ahead-of-entry
    # price: a string target was silently dropped so the pine
    # fallback passed a gate the real TP1 fails, and a
    # wrong-side first target let the far rung pose as TP1
    # (judge8c).  Decimal is an exact price a producer may
    # emit — read it, never drop it to the fallback.
    from decimal import Decimal
    ahead = []
    for _t in targets:
        if isinstance(_t, Decimal):
            try:
                _v = float(_t)
            except (TypeError, ValueError, OverflowError):
                _v = None
            _v = _v if _v is not None \
                and math.isfinite(_v) else None
        else:
            _v = _finite(_t)
        if _v is None or _v <= 0 \
                or (_v - entry) * d <= entry * 1e-5:
            return False, (
                "corrupt-targets: a declared target is not a "
                "readable ahead-of-entry price — gate closed, "
                "no fallback TP1")
        ahead.append(_v)
    if ahead:
        tp1 = min(ahead, key=lambda t: abs(t - entry))
        tp1_r = (tp1 - entry) * d / risk
        tp1_src = "nearest-target"
    else:
        kind = _get(signal, "kind", "")
        if not isinstance(kind, str):
            kind = ""
        # Exact kind identity: substring matching let
        # "not_choch_fvg_fake" mint the 2R fallback
        # (judge7c).  The sleeve's kind is sleeve_choch_fvg.
        is_fvg = (playbook == "fvg_midline") or kind in (
            "choch_fvg", "sleeve_choch_fvg")
        tp1_r = 2.0 if is_fvg else 1.5
        tp1_src = ("fvg-fixed-2R-fallback" if is_fvg
                   else "pine-tp1RR-default")

    # Leg 2 — TP1 net of the cost term must clear the floor (pine:
    # tp1RR - cost_px / risk >= minNetRR).
    cost_r = cost_px / risk
    net_tp1_r = tp1_r - cost_r
    if not (math.isfinite(tp1_r) and math.isfinite(net_tp1_r)):
        return False, "corrupt-geometry: TP1 R is not finite"
    if net_tp1_r < min_net:
        return False, (
            f"net-tp1-r-too-low: tp1_r {tp1_r:.2f} ({tp1_src}) - "
            f"cost/risk {cost_r:.2f} = {net_tp1_r:.2f} < "
            f"{min_net:g}")
    return True, ""


@dataclass
class EngineReport:
    live_outcomes: list[Outcome] = field(default_factory=list)
    live_metrics: dict = field(default_factory=dict)
    shadow: dict = field(default_factory=dict)      # playbook -> metrics
    scored: dict = field(default_factory=dict)      # playbook -> [ScoredCandidate]
    risk_log: list[dict] = field(default_factory=list)
    skips: dict = field(default_factory=dict)       # reason -> count
    journal_path: str = ""


def _sound_outcome(o) -> bool:
    """A pre-simulated outcome the book may trust: exact
    indices in causal order, exact direction, finite score
    and R.  NaN score booked, inf R poisoned the balance,
    and exit_index=-5 unlocked overlap before this check."""
    sig = getattr(o, "signal", None)
    if sig is None or not _dir(getattr(sig, "direction", None)):
        return False
    score = _finite(getattr(sig, "score", None))
    # Scores are a ~0-100 dial and R a small multiple: a
    # finite 1e308 score/R booked and poisoned ranking and
    # balance arithmetic (judge6c).
    if score is None or abs(score) > 1000.0:
        return False
    idx = getattr(sig, "index", None)
    entry = getattr(o, "entry_index", None)
    exit_ = getattr(o, "exit_index", None)
    hold = getattr(o, "hold_bars", None)
    if not all(isinstance(v, numbers.Integral)
               and not isinstance(v, bool)
               for v in (idx, entry, exit_, hold)):
        return False
    if not (0 <= int(idx) <= int(entry) <= int(exit_)
            <= 10 ** 7 and 0 <= int(hold) <= 10 ** 7):
        return False
    r_net = _finite(getattr(o, "r_net", None))
    reason = getattr(o, "exit_reason", None)
    return (r_net is not None and abs(r_net) <= 1000.0
            and isinstance(reason, str) and len(reason) <= 256)


def _sound_candidate(cand) -> bool:
    base = _finite(getattr(cand, "base_score", None))
    return (isinstance(getattr(cand, "playbook", None), str)
            and bool(cand.playbook.strip())
            and len(cand.playbook) <= 128
            and base is not None and abs(base) <= 1000.0
            and _sound_outcome(getattr(cand, "outcome", None)))


def _gate_result(result, what: str) -> tuple[bool, str]:
    """Normalize a playbook gate return; junk/exception shape
    is a failed gate, never a pass and never a crash."""
    if isinstance(result, (list, tuple)) and len(result) == 2 \
            and isinstance(result[0], bool) \
            and isinstance(result[1], str):
        return result[0], result[1]
    return False, f"{what} returned an unreadable verdict"


def _call_gate(fn, what: str, *args) -> tuple[bool, str]:
    try:
        return _gate_result(fn(*args), what)
    except Exception as exc:  # noqa: BLE001 - gate crash = closed
        return False, f"{what} raised {type(exc).__name__}: {exc}"



class ConfluenceEngine:
    """Ranks playbook candidates by confluence and runs the books.

    ``risk_mode``: "enforce" (live trading — a denied trade is skipped)
    or "shadow" (backtest — every risk decision is computed and logged
    but the historical sequence is never altered, so the anchor canary
    stays exact).
    """

    def __init__(self, playbooks: list[Playbook], risk_guards: RiskGuards,
                 journal: TradeJournal,
                 cfg: ConfluenceConfig | None = None,
                 risk_mode: str = "shadow") -> None:
        if risk_mode not in ("enforce", "shadow"):
            raise ValueError(f"risk_mode {risk_mode!r} is not "
                             "'enforce'/'shadow'")
        self.playbooks = list(playbooks) \
            if isinstance(playbooks, (list, tuple)) else []
        self.risk = risk_guards
        self.journal = journal
        self.cfg = cfg if cfg is not None else ConfluenceConfig()
        self.risk_mode = risk_mode

    # ------------------------------------------------------------ scoring
    def score(self, cand: Candidate, ctx: EngineContext,
              pb: Playbook) -> ScoredCandidate:
        bonus, notes = context_bonuses(cand, ctx, self.cfg)
        mb, mnotes = map_bonuses(cand, pb, ctx)
        sig = _get(_get(cand, "outcome"), "signal")
        tb, tnotes = trap_bonuses(
            _get(sig, "index"),
            _get(sig, "direction"),
            _get(pb, "name"), ctx, self.cfg)
        fb, fnotes = forecast_bonuses(
            _get(sig, "index"),
            _get(sig, "direction"),
            _get(ctx, "forecast_table"), self.cfg)
        base = _finite(_get(cand, "base_score"))
        base = base if base is not None \
            and abs(base) <= 1000.0 else 0.0
        total = base + bonus + mb + tb + fb
        return ScoredCandidate(
            candidate=cand,
            confluence=total if math.isfinite(total) else 0.0,
            bonuses=notes + mnotes + tnotes + fnotes)

    # ------------------------------------------------- paper signals
    def gate_paper_signal(self, pb: Playbook, signal,
                          ctx: EngineContext,
                          hierarchy_verdict: dict | None = None,
                          spread_px: float | None = None,
                          chain_required: bool = True
                          ) -> tuple[bool, str]:
        """The context gates for a PAPER (backtest / paper-loop)
        signal — the same gates the batch path applies, in the same
        order, plus the all-timeframe hierarchy gate (gate 0, first).

        PAPER ONLY, never live (survey finding 3.1): the live MT5
        path never calls this gate — its hard lines run through
        :meth:`hard_line_check` / :meth:`hard_line_findings`,
        which deliberately exclude gates 0–0e (hierarchy
        permission, regime/sweep/cooldown scoping and the narrative
        chain are score inputs and funding events on the live path,
        never permission).  Only the paper/backtest runner calls
        this gate, so paper trades are hierarchy/regime/sweep/
        cooldown/narrative gated while live trades are not — the
        two paths do not gate alike, and nothing here should be
        cited as a live gate.

        0. hierarchy (when a verdict is supplied): the D1 -> H4 ->
           H1 -> entry-clock chain must permit this signal's
           direction.  A hierarchy-blocked signal never fires — that
           is the correct behaviour, not a regression.  ``None``
           means no stack was available (legacy single-TF feed):
           the gate is skipped, not faked.
        0b. regime (when a verdict is supplied): the playbook's
           ``regime_scope`` must match the verdict's ``regime`` —
           range playbooks never fire in TREND verdicts, trend
           playbooks never fire in RANGE verdicts.  Verdicts that
           predate the regime field default to "trend", as do
           playbooks without ``regime_scope``; a present-but-
           unknown regime value is blocked for every scope.  "hold" verdicts
           never reach here (``allowed`` is False, gate 0 blocks).
           ``breakout_trend`` counts as ``trend`` for scoping
           (trend playbooks arm in the breakout direction; the
           breakout playbook itself is scope "both").
        0c. sweep confirmation: a playbook with
           ``requires_sweep_confirmation`` fires only when the
           verdict lists its edge in ``sweep_confirmed_edges``
           (wick + close inside + M15 BOS reclaim + FVG, per the
           boundary machine).  Wick alone never fires.
        0d. edge cooldown: a range-scoped playbook never fires on
           an edge listed in the verdict's ``cooldown_edges``
           (false breakout / Close-Rule invalidation, 2 H1 bars).
        1. session scope (first-class; never fires outside it),
        2. the playbook's required-context tripwire,
        3. the measured hunting-ground exclusions,
        4. the broker-cost gate (``cost_gate_ok``): the planned
           stop must clear twice the cost and TP1 net of cost must
           clear the floor.  ``spread_px`` (live tick spread) is
           the cost when available; without it the ``cost_bps``
           estimate is used (paper loop).
        """
        if pb is None or signal is None or ctx is None:
            return False, "gate inputs unmeasured (junk)"
        if not _dir(getattr(signal, "direction", None)):
            return False, "no-direction: signal direction is not +1/-1"
        if hierarchy_verdict is not None:
            if not isinstance(hierarchy_verdict, dict):
                return False, "hierarchy verdict unmeasured (junk)"
            # Exact verdict fields BEFORE paper_verdict_permits
            # (which int()-coerces): "yes"/"1"/True never permit.
            if not isinstance(hierarchy_verdict.get("allowed"), bool):
                return False, "hierarchy verdict unmeasured (allowed)"
            if hierarchy_verdict["allowed"] and \
                    _dir(hierarchy_verdict.get("direction")) != \
                    _dir(signal.direction):
                return False, ("hierarchy:direction_mismatch: verdict "
                               "direction is not the signal direction")
            from .live.hierarchy import paper_verdict_permits
            try:
                ok, reason = paper_verdict_permits(
                    hierarchy_verdict, _dir(signal.direction))
            except Exception as exc:  # noqa: BLE001
                return False, f"hierarchy verdict unreadable: {exc}"
            if not ok:
                return False, reason if isinstance(reason, str) \
                    else "hierarchy blocked"
            scope = getattr(pb, "regime_scope", "trend")
            if scope not in ("trend", "range", "both"):
                return False, (f"regime: playbook regime_scope "
                               f"{scope!r} is unknown — blocked")
            # A verdict that PREDATES the regime field defaults
            # to trend (documented); a regime field that is
            # PRESENT but unknown ("TREND"/junk/None/123) is a
            # corrupt read — unknown regime is blocked for every
            # scope, never waved through as "not trend/range".
            regime = hierarchy_verdict.get("regime", "trend")
            if regime not in ("trend", "range", "breakout_trend"):
                return False, (f"regime: verdict regime {regime!r} "
                               "is unknown — blocked")
            effective = "trend" if regime == "breakout_trend" \
                else regime
            if scope != "both" and scope != effective:
                return False, (
                    f"regime: {getattr(pb, 'name', '?')} is "
                    f"{scope}-scoped, verdict is {regime} regime "
                    "— no mixing")
            if getattr(pb, "requires_sweep_confirmation",
                       False) is True:
                side = "high" if _dir(signal.direction) < 0 else "low"
                confirmed = hierarchy_verdict.get(
                    "sweep_confirmed_edges")
                if not isinstance(confirmed, (list, tuple, set, frozenset)) \
                        or not all(isinstance(e, str)
                                   for e in confirmed):
                    confirmed = []
                if side not in confirmed:
                    return False, (
                        "sweep_unconfirmed: wick alone — awaiting "
                        "reclaim close (M15 BOS + FVG) on the "
                        f"{side} edge")
            if scope == "range":
                side = "high" if _dir(signal.direction) < 0 else "low"
                cooling = hierarchy_verdict.get("cooldown_edges")
                if not isinstance(cooling, (list, tuple, set, frozenset)):
                    cooling = []
                if side in cooling:
                    return False, (
                        f"cooldown: {side} edge cooling after false "
                        f"breakout / invalidation — no range trade")
            if chain_required is not False and \
                    getattr(pb, "requires_narrative_chain",
                            False) is True:
                from .live.narrative import chain_check
                narr = hierarchy_verdict.get("narrative")
                if narr is None:
                    return False, (
                        "narrative chain unproven: verdict carries "
                        "no narrative state — chain never confirmed")
                ok, why = _call_gate(chain_check, "narrative chain",
                                     narr, _dir(signal.direction))
                if not ok:
                    return False, f"narrative: {why}"
        return self.hard_line_check(pb, signal, ctx,
                                    spread_px=spread_px)

    def hard_line_findings(self, pb: Playbook, signal,
                           ctx: EngineContext,
                           spread_px: float | None = None
                           ) -> list[dict]:
        """The four hard-line checks as FINDINGS, not a veto.

        Rebuild 2026-11-28: on the arrival path the hard lines
        (session scope, required-context tripwire, hunting-ground
        exclusions, broker-cost gate) are evidence, never gates —
        the score becomes a judgment input and only the owner's
        risk rules gate.  This runs ALL FOUR checks without
        short-circuiting and returns one
        finding per check: ``{"check": name, "ok": bool,
        "reason": str}`` — the caller attaches the failing ones
        to the candidate's evidence and proceeds.  hard_line_check
        itself is unchanged (the native routes still gate on it).
        """
        idx = getattr(signal, "index", None)
        checks = [
            ("session_scope",
             lambda: self._session_allowed(pb, idx, ctx)),
            ("required_context",
             lambda: _call_gate(
                 getattr(pb, "check_live_signal", None)
                 or (lambda *a: (False, "no tripwire")),
                 "required-context tripwire", signal, ctx)),
            ("hunting_ground",
             lambda: self._check_hunting_ground_signal(pb, signal, ctx)),
            ("cost_gate",
             lambda: cost_gate_ok(
                 signal, getattr(signal, "entry_ref", None),
                 self.cfg, playbook=getattr(pb, "name", None),
                 spread_px=spread_px)),
        ]
        findings: list[dict] = []
        for name, fn in checks:
            try:
                ok, reason = _gate_result(fn(), name)
            except Exception as exc:  # noqa: BLE001
                ok, reason = False, f"{name} raised {type(exc).__name__}"
            if name == "required_context" and not ok and \
                    not reason.startswith("required-context"):
                reason = f"required-context tripwire: {reason}"
            if name == "cost_gate" and not ok and \
                    not reason.startswith("cost_gate"):
                reason = f"cost_gate: {reason}"
            findings.append({"check": name, "ok": ok,
                             "reason": "" if ok else reason})
        return findings

    def hard_line_check(self, pb: Playbook, signal,
                        ctx: EngineContext,
                        spread_px: float | None = None
                        ) -> tuple[bool, str]:
        """REWORK hard lines only (spec §3.1 / §4.4): the checks
        that remain GATES on the MT5 arrival path — session scope
        (gate 1, a playbook declaration), the playbook's own
        required-context tripwire (gate 2), the measured
        hunting-ground exclusions (gate 3) and the broker-cost
        gate (gate 4).  Hierarchy permission (gate 0), the
        regime/sweep/cooldown scoping (0b-0d) and the narrative
        chain (0e) are deliberately NOT here: on the arrival path
        they are score inputs (Macro block, traffic-light scalar)
        and funding events, never permission.  The full paper gate
        above is untouched for the paper runner."""
        for finding in self.hard_line_findings(
                pb, signal, ctx, spread_px=spread_px):
            if not finding["ok"]:
                return False, finding["reason"]
        return True, ""

    def score_live_signal(self, pb: Playbook, signal,
                          ctx: EngineContext,
                          hierarchy_verdict: dict | None = None
                          ) -> tuple[float, list[str]]:
        """Confluence for a live signal: base + feature bonuses + map
        bonuses + forecaster quality dial.  Same arithmetic as the batch
        :meth:`score`.

        When ``hierarchy_verdict`` carries ``volume`` (MT5 bars — see
        ``live/volume.py``), the old bots' bounded volume confirmation
        (``clip((ratio - 1) / 2, -0.5, 0.5)``) is added UNSCALED:
        the scale is the old bots', not a new invented weight.  Volume
        never gates — it only nudges the score.
        """
        idx = getattr(signal, "index", None)
        direction = getattr(signal, "direction", None)
        bonus, notes = _signal_bonuses(idx, direction, signal,
                                       ctx, self.cfg)
        mb, mnotes = self._map_bonuses_signal(pb, signal, ctx)
        tb, tnotes = trap_bonuses(idx, direction,
                                  getattr(pb, "name", None),
                                  ctx, self.cfg)
        fb, fnotes = forecast_bonuses(
            idx, direction, getattr(ctx, "forecast_table", None),
            self.cfg)
        if isinstance(hierarchy_verdict, dict):
            for key, loader in (("volume", "volume_bonus"),
                                ("dxy_corr", "dxy_bonus")):
                try:
                    if key == "volume":
                        from .live.volume import volume_bonus as fn
                        label = "volume confirmation"
                    else:
                        from .live.dxy import dxy_bonus as fn
                        label = "DXY correlation"
                    value, note = fn(hierarchy_verdict.get(key))
                except Exception:  # noqa: BLE001,S112 - absent bonus
                    continue
                value = _finite(value)
                # Both producers are bounded nudges (|v| <=
                # 0.5); the old 100 cap let a forged return
                # mint +200 across the two (judge6c).
                if value is not None and value != 0.0 \
                        and abs(value) <= 5.0:
                    bonus += value
                    note = note[:200] if isinstance(note, str) \
                        else ""
                    notes.append(f"{value:+g} {label} ({note})")
        base = _finite(getattr(signal, "score", None))
        total = (base if base is not None
                 and abs(base) <= 1000.0 else 0.0) \
            + bonus + mb + tb + fb
        return (total if math.isfinite(total) else 0.0,
                notes + mnotes + tnotes + fnotes)

    @staticmethod
    def _session_allowed(pb: Playbook, signal_index: int,
                         ctx: EngineContext) -> tuple[bool, str]:
        """Session scope is first-class: a session-scoped playbook never
        fires outside its session.  "any" fires everywhere.  An
        unknown scope word is corrupt, never "any"."""
        scope = getattr(pb, "session_scope", None)
        if scope == "any":
            return True, ""
        if scope not in ("asia", "london", "overlap", "newyork",
                         "off"):
            return False, f"session_scope={scope!r} is unknown"
        states = getattr(ctx, "states", None)
        if not isinstance(states, (list, tuple)) \
                or not _index_ok(signal_index, len(states)) \
                or states[int(signal_index)] is None:
            return False, "no chart state for session-scope check"
        sess = getattr(states[int(signal_index)], "session", None)
        if sess != scope:
            return False, (
                f"session_scope={scope}: signal fired in "
                f"{sess} session")
        return True, ""

    @staticmethod
    def _hunting_ground_check(pb, ctx, signal_index,
                              direction) -> tuple[bool, str]:
        """The measured hunting ground: excluded cells never fire."""
        if pb is None or ctx is None:
            return False, "hunting-ground inputs unmeasured (junk)"
        hg = getattr(pb, "hunting_ground", None)
        excluded = getattr(hg, "excluded", None)
        if excluded is None:
            return True, ""
        if not isinstance(excluded, (list, tuple, set, frozenset)):
            return False, "hunting-ground exclusions unreadable"
        if not excluded:
            return True, ""
        states = getattr(ctx, "states", None)
        if not isinstance(states, (list, tuple)) \
                or not _index_ok(signal_index, len(states)) \
                or states[int(signal_index)] is None \
                or not _dir(direction):
            return False, "no chart state for hunting-ground check"
        try:
            levels = context_levels(states, int(signal_index),
                                    _dir(direction))
        except Exception:  # noqa: BLE001
            return False, "hunting-ground levels unreadable"
        if not isinstance(levels, dict):
            return False, "hunting-ground levels unreadable"
        for cell in excluded:
            if not (isinstance(cell, tuple) and len(cell) == 2
                    and isinstance(cell[0], str)
                    and isinstance(cell[1], str)):
                return False, "hunting-ground exclusion cell corrupt"
            dim, level = cell
            if levels.get(dim) == level:
                return False, (
                    f"outside hunting ground: {dim}={level} is excluded "
                    f"for {getattr(pb, 'name', '?')} "
                    "(measured context map)")
        return True, ""

    def _check_hunting_ground_signal(self, pb: Playbook, signal,
                                     ctx: EngineContext) -> tuple[bool, str]:
        return self._hunting_ground_check(
            pb, ctx, getattr(signal, "index", None),
            getattr(signal, "direction", None))

    def _map_bonuses_signal(self, pb: Playbook, signal,
                            ctx: EngineContext) -> tuple[float, list[str]]:
        return _map_bonus_total(pb, ctx,
                                getattr(signal, "index", None),
                                getattr(signal, "direction", None))

    # -------------------------------------------------- context gates
    @staticmethod
    def _check_session_scope(pb: Playbook, cand: Candidate,
                             ctx: EngineContext) -> tuple[bool, str]:
        sig = getattr(getattr(cand, "outcome", None), "signal", None)
        return ConfluenceEngine._session_allowed(
            pb, getattr(sig, "index", None), ctx)

    @staticmethod
    def _check_hunting_ground(pb: Playbook, cand: Candidate,
                              ctx: EngineContext) -> tuple[bool, str]:
        sig = getattr(getattr(cand, "outcome", None), "signal", None)
        return ConfluenceEngine._hunting_ground_check(
            pb, ctx, getattr(sig, "index", None),
            getattr(sig, "direction", None))

    def _context_skip(self, rep: EngineReport, ctx: EngineContext,
                      pb: Playbook, sc: ScoredCandidate,
                      reason: str) -> None:
        """A candidate blocked by a context gate — session scope,
        setup tripwire, or hunting ground.  Loud skip: this is the
        trader's discipline (or a system bug), never a silent drop."""
        self._skip(rep, ctx, sc, "context-violation", reason)
        cand = getattr(sc, "candidate", None)
        sig = getattr(getattr(cand, "outcome", None), "signal", None)
        self.journal.log_note(
            "CONTEXT GATE — candidate blocked outside its playbook's "
            "declared context; never booked",
            playbook=getattr(pb, "name", "unknown"),
            bar=getattr(sig, "index", None),
            direction=_dir(getattr(sig, "direction", None)),
            reason=reason,
            thesis=getattr(cand, "thesis", ""))

    # --------------------------------------------------------------- run
    def run(self, ctx: EngineContext) -> EngineReport:
        journal_path = _get(self.journal, "path", "")
        rep = EngineReport(
            journal_path=journal_path[:4096]
            if isinstance(journal_path, str) else "")
        scored: dict[str, list[ScoredCandidate]] = {}
        # One identity per playbook name: a duplicate name
        # overwrote scored[name] and the live loop then
        # extended the same candidates twice — one trade
        # booked twice (judge5a).  First voice wins.
        playbooks = []
        seen_names = set()
        for pb in self.playbooks:
            name = _get(pb, "name")
            if isinstance(name, str) and name \
                    and name not in seen_names:
                seen_names.add(name)
                playbooks.append(pb)
        for pb in playbooks:
            kept: list[ScoredCandidate] = []
            try:
                cands = pb.candidates(ctx)
            except Exception as exc:  # noqa: BLE001
                self.journal.log_note(
                    "playbook scan raised — no candidates booked",
                    playbook=pb.name, reason=f"{type(exc).__name__}: {exc}")
                cands = []
            if not isinstance(cands, (list, tuple)):
                cands = []
            for c in cands:
                base = _finite(getattr(c, "base_score", None))
                probe = ScoredCandidate(
                    candidate=c,
                    confluence=base if base is not None else 0.0)
                if not _sound_candidate(c):
                    self._context_skip(
                        rep, ctx, pb, probe,
                        "corrupt candidate (index/direction/score/R "
                        "unreadable) — never booked")
                    continue
                ok, reason = self._check_session_scope(pb, c, ctx)
                if not ok:
                    self._context_skip(rep, ctx, pb, probe, reason)
                    continue
                ok, reason = _call_gate(
                    getattr(pb, "check_context", None)
                    or (lambda *a: (False, "no tripwire")),
                    "required-context tripwire", c, ctx)
                if not ok:
                    self._context_skip(
                        rep, ctx, pb, probe,
                        f"SYSTEM BUG CANDIDATE: {reason}")
                    continue
                ok, reason = self._check_hunting_ground(pb, c, ctx)
                if not ok:
                    self._context_skip(rep, ctx, pb, probe, reason)
                    continue
                kept.append(self.score(c, ctx, pb))
            scored[pb.name] = kept
        rep.scored = scored

        live_cands = []
        for pb in playbooks:
            if getattr(pb, "live", None) is not True:
                continue
            threshold = _finite(getattr(pb, "live_threshold", None))
            if threshold is None:
                continue
            live_cands.extend(
                sc for sc in scored[pb.name]
                if _finite(sc.candidate.base_score) is not None
                and sc.candidate.base_score >= threshold)
        rep.live_outcomes = self._run_live_book(ctx, live_cands, rep)
        years = _finite(getattr(ctx, "years", None))
        rep.live_metrics = book_metrics(
            rep.live_outcomes, years if years and years > 0 else 1.0)

        for pb in playbooks:
            if getattr(pb, "live", None) is True:
                continue
            outs = [sc.candidate.outcome for sc in scored[pb.name]]
            book = self._greedy(outs, 0.0)
            rep.shadow[pb.name] = {
                "book": book_metrics(
                    book, years if years and years > 0 else 1.0),
                "n_candidates": len(outs),
            }
            for sc in scored[pb.name]:
                self._journal_shadow(ctx, sc)
        return rep

    # ----------------------------------------------------------- live book
    @staticmethod
    def _greedy(outcomes: list[Outcome],
                threshold: float) -> list[Outcome]:
        """One position at a time, chronological.  Identical to the
        harness's build_book for a single playbook (the anchor canary
        depends on it) — for sound outcomes; corrupt ones (NaN
        score, inf R, exit before entry / negative exit unlocking
        overlap) are skipped, never booked."""
        thr = _finite(threshold)
        if thr is None or not isinstance(outcomes, (list, tuple)):
            return []
        # The identical outcome object twice is one trade,
        # never two fills (judge5a).
        seen_ids = set()
        seen_trades: set[tuple] = set()
        sound = []
        for o in outcomes:
            if id(o) in seen_ids:
                continue
            seen_ids.add(id(o))
            if _sound_outcome(o):
                # A copied outcome (distinct object, same
                # bar/entry/exit/direction) is one trade:
                # exit==index copies booked twice (judge7c).
                _sig = o.signal
                # R is not identity: a copy with R respelled
                # by epsilon booked a second fill at the
                # same bar (judge8c).
                _trade = (int(_sig.index), int(o.entry_index),
                          int(o.exit_index),
                          _dir(_sig.direction))
                if _trade in seen_trades:
                    continue
                seen_trades.add(_trade)
                sound.append(o)
        book: list[Outcome] = []
        free_from = -1
        for o in sorted(sound, key=lambda x: int(x.signal.index)):
            if float(o.signal.score) < thr:
                continue
            if int(o.signal.index) < free_from:
                continue
            book.append(o)
            free_from = int(o.exit_index)
        return book

    def _run_live_book(self, ctx: EngineContext,
                       live_cands: list[ScoredCandidate],
                       rep: EngineReport) -> list[Outcome]:
        if not isinstance(live_cands, (list, tuple)):
            return []
        sound = []
        for sc in live_cands:
            cand = getattr(sc, "candidate", None)
            if _sound_candidate(cand) \
                    and _finite(getattr(sc, "confluence", None)) \
                    is not None:
                sound.append(sc)
            elif isinstance(getattr(rep, "skips", None), dict):
                rep.skips["corrupt-candidate"] = \
                    rep.skips.get("corrupt-candidate", 0) + 1
        # Same-bar conflicts (two playbooks, one bar) resolve to the
        # higher confluence — the trader takes the better setup.
        ordered = sorted(
            sound,
            key=lambda sc: (int(sc.candidate.outcome.signal.index),
                            -float(sc.confluence)))
        book: list[Outcome] = []
        free_from = -1
        seen_trades: set[tuple] = set()
        balance = _finite(getattr(ctx, "start_balance", None))
        if balance is None or balance <= 0:
            return []
        for sc in ordered:
            cand = sc.candidate
            o = cand.outcome
            threshold = self._live_threshold_for(cand.playbook)
            if threshold is None \
                    or float(o.signal.score) < threshold:
                continue
            _trade = (int(o.signal.index),
                      int(o.entry_index), int(o.exit_index),
                      _dir(o.signal.direction))
            if _trade in seen_trades:
                # A copied candidate (R respelled by epsilon)
                # is one trade, never a second same-bar fill
                # (judge8c; the greedy book's rule, live).
                self._skip(rep, ctx, sc, "position-lock",
                           "duplicate trade identity")
                continue
            if int(o.signal.index) < free_from:
                kind = getattr(book[-1].signal, "kind", "?") \
                    if book else "?"
                self._skip(rep, ctx, sc, "position-lock",
                           f"already in a position from {kind}")
                continue
            risk_money = 0.01 * balance
            try:
                decision = self.risk.check_new_trade(
                    balance=balance, open_risk_money=0.0,
                    new_risk_money=risk_money, open_count=0)
                allowed = getattr(decision, "allowed", None)
                reason = getattr(decision, "reason", "")
            except Exception as exc:  # noqa: BLE001
                allowed, reason = None, f"risk raised {type(exc).__name__}"
            if not isinstance(allowed, bool):
                allowed = False
                reason = reason or "risk verdict unreadable"
            if not isinstance(reason, str):
                reason = str(reason)
            rep.risk_log.append({
                "bar": int(o.signal.index), "playbook": cand.playbook,
                "allowed": allowed
                if self.risk_mode == "enforce" else True,
                "risk_would_allow": allowed,
                "reason": reason,
                "mode": self.risk_mode,
            })
            if self.risk_mode == "enforce" and not allowed:
                self._skip(rep, ctx, sc, "risk",
                           f"risk gate denied: {reason}")
                continue
            if self.risk_mode == "shadow" and not allowed:
                self.journal.log_note(
                    "risk would have blocked this trade in live mode",
                    playbook=cand.playbook, bar=int(o.signal.index),
                    reason=reason)
            pnl_money = float(o.r_net) * risk_money
            new_balance = balance * (1.0 + float(o.r_net) * 0.01)
            if not (math.isfinite(pnl_money)
                    and math.isfinite(new_balance)
                    and new_balance > 0):
                self._skip(rep, ctx, sc, "corrupt-candidate",
                           "R would poison the balance — never booked")
                continue
            seen_trades.add(_trade)
            self._journal_open(ctx, sc, risk_money)
            book.append(o)
            free_from = int(o.exit_index)
            balance = new_balance
            self.risk.record_outcome(pnl_money, balance)
            self._journal_close(ctx, sc, pnl_money)
        return book

    def _live_threshold_for(self, playbook_name: str) -> float | None:
        for pb in self.playbooks:
            if getattr(pb, "name", None) == playbook_name:
                return _finite(getattr(pb, "live_threshold", None))
        # Unknown/respelled playbook: no threshold, no book.
        # The old 60.0 default funded a forged candidate
        # under a name the engine never registered (judge7c).
        return None

    # ------------------------------------------------------------ journal
    @staticmethod
    def _bar_price(ctx, column: str, index) -> float:
        """Bar price at an exact in-range index, else NaN
        (absent).  A negative index never wraps to the last
        (future) bar."""
        df = getattr(ctx, "df", None)
        try:
            n = len(df)
            if not _index_ok(index, n):
                return float("nan")
            value = _finite(df[column].to_numpy()[int(index)])
        except Exception:  # noqa: BLE001
            return float("nan")
        return value if value is not None and value > 0 \
            else float("nan")

    def _journal_open(self, ctx: EngineContext, sc: ScoredCandidate,
                      risk_money: float) -> None:
        cand = getattr(sc, "candidate", None)
        o = getattr(cand, "outcome", None)
        sig = getattr(o, "signal", None)
        states = getattr(ctx, "states", None)
        s = states[int(sig.index)] if isinstance(
            states, (list, tuple)) and sig is not None \
            and _index_ok(getattr(sig, "index", None),
                          len(states)) else None
        fs = getattr(s, "features", None) if s is not None else None
        phase = getattr(getattr(fs, "phase", None), "phase",
                        "unknown")
        if not isinstance(phase, str):
            phase = "unknown"
        entry = self._bar_price(ctx, "open",
                                getattr(o, "entry_index", None))
        stop = _finite(getattr(sig, "invalidation", None))
        stop = stop if stop is not None and stop > 0 \
            else float("nan")
        base = _finite(getattr(cand, "base_score", None))
        conf = _finite(getattr(sc, "confluence", None))
        atr = _finite(getattr(s, "atr", None)) if s is not None \
            else None
        risk_atr = None
        if atr is not None and atr > 0 \
                and math.isfinite(entry) and math.isfinite(stop):
            risk_atr = abs(entry - stop) / atr
            if not math.isfinite(risk_atr):
                risk_atr = None
        bonuses = getattr(sc, "bonuses", None)
        self.journal.log_open(
            alert_id=f"cfx-{getattr(cand, 'playbook', '?')}-"
                     f"{getattr(sig, 'index', '?')}",
            instrument=getattr(ctx, "instrument", ""),
            mode="swing",
            playbook=getattr(cand, "playbook", "unknown"),
            phase=phase,
            direction=_dir(getattr(sig, "direction", None)),
            score=conf if conf is not None else float("nan"),
            source="confluence-engine", ticket=None, entry=entry,
            stop=stop, volume=0.0,
            risk_money=_finite(risk_money)
            if _finite(risk_money) is not None else float("nan"),
            factors=[getattr(cand, "thesis", "")
                     if isinstance(getattr(cand, "thesis", None), str)
                     else "",
                     f"base {base:.1f}" if base is not None
                     else "base absent",
                     f"confluence {conf:.1f}" if conf is not None
                     else "confluence absent"]
            + ([b for b in bonuses if isinstance(b, str)]
               if isinstance(bonuses, (list, tuple)) else []),
            risk_atr=risk_atr)

    def _journal_close(self, ctx: EngineContext, sc: ScoredCandidate,
                       pnl_money: float) -> None:
        cand = getattr(sc, "candidate", None)
        o = getattr(cand, "outcome", None)
        sig = getattr(o, "signal", None)
        r_net = _finite(getattr(o, "r_net", None))
        hold = getattr(o, "hold_bars", None)
        self.journal.log_close(
            alert_id=f"cfx-{getattr(cand, 'playbook', '?')}-"
                     f"{getattr(sig, 'index', '?')}",
            exit_price=self._bar_price(
                ctx, "close", getattr(o, "exit_index", None)),
            reason=getattr(o, "exit_reason", "")
            if isinstance(getattr(o, "exit_reason", None), str)
            else "",
            pnl_money=_finite(pnl_money)
            if _finite(pnl_money) is not None else float("nan"),
            r_net=r_net if r_net is not None else float("nan"),
            hold_bars=int(hold) if isinstance(
                hold, numbers.Integral)
            and not isinstance(hold, bool) and hold >= 0 else 0,
            partial_taken=getattr(o, "partial_taken", False) is True)

    def _journal_shadow(self, ctx: EngineContext,
                        sc: ScoredCandidate) -> None:
        cand = getattr(sc, "candidate", None)
        o = getattr(cand, "outcome", None)
        sig = getattr(o, "signal", None)
        self.journal.log_note(
            "shadow candidate graded (paper only — not in live P&L)",
            playbook=getattr(cand, "playbook", "unknown"),
            bar=getattr(sig, "index", None),
            direction=_dir(getattr(sig, "direction", None)),
            base_score=_finite(getattr(cand, "base_score", None)),
            confluence=_finite(getattr(sc, "confluence", None)),
            r_net=_finite(getattr(o, "r_net", None)),
            exit_reason=getattr(o, "exit_reason", ""),
            thesis=getattr(cand, "thesis", ""),
            bonuses=[b for b in getattr(sc, "bonuses", [])
                     if isinstance(b, str)]
            if isinstance(getattr(sc, "bonuses", None),
                          (list, tuple)) else [])

    def _skip(self, rep: EngineReport, ctx: EngineContext,
              sc: ScoredCandidate, reason: str, detail: str) -> None:
        if isinstance(getattr(rep, "skips", None), dict):
            rep.skips[reason] = rep.skips.get(reason, 0) + 1
        cand = getattr(sc, "candidate", None)
        sig = getattr(getattr(cand, "outcome", None), "signal", None)
        conf = _finite(getattr(sc, "confluence", None))
        self.journal.log_skip(
            alert_id=f"cfx-{getattr(cand, 'playbook', '?')}-"
                     f"{getattr(sig, 'index', '?')}",
            instrument=getattr(ctx, "instrument", ""), mode="swing",
            direction=_dir(getattr(sig, "direction", None)),
            score=conf if conf is not None else float("nan"),
            playbook=f"{getattr(cand, 'playbook', 'unknown')} "
                     f"(skipped: {reason} — {detail})")
