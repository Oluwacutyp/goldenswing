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
from dataclasses import dataclass, field

from .backtest.harness import Outcome, book_metrics
from .contextmap import context_levels
from .execution.learning import TradeJournal
from .execution.risk import GuardDecision, RiskGuards
from .features import gating
from .playbooks.base import Candidate, EngineContext, Playbook


def _finite(value, default=None):
    if isinstance(value, bool):
        return default
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return out if math.isfinite(out) else default


def _dir(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value in (1, -1):
        return value
    if isinstance(value, float) and value in (1.0, -1.0):
        return int(value)
    return 0


def _index_ok(index, length) -> bool:
    return (isinstance(index, int) and not isinstance(index, bool)
            and 0 <= index < length)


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
        defaults = ConfluenceConfig.__dataclass_fields__
        for name in ("bonus_aoc", "bonus_divergence",
                     "bonus_magnet", "bonus_forecast_agree",
                     "bonus_trap_boost", "bonus_forecast_single",
                     "magnet_tol_atr", "cost_bps"):
            v = _finite(getattr(self, name))
            if v is None or v < 0:
                setattr(self, name, defaults[name].default)
            else:
                setattr(self, name, v)
        v = _finite(self.forecast_top_pct)
        self.forecast_top_pct = (v if v is not None
                                 and 0 < v <= 100
                                 else defaults[
                                     "forecast_top_pct"].default)
        v = _finite(self.min_net_tp1_r)
        self.min_net_tp1_r = (v if v is not None
                              else defaults["min_net_tp1_r"].default)


@dataclass
class ScoredCandidate:
    candidate: Candidate
    confluence: float
    bonuses: list[str] = field(default_factory=list)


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
    s = states[signal_index]
    fs = s.features
    total = 0.0
    notes: list[str] = []

    if fs is not None:
        for delta, factor in gating.aoc_gate(
                s, fs, d, getattr(signal, "kind", None)):
            if _finite(delta) is None or delta <= 0:
                continue
            _factors = getattr(signal, "factors", None)
            already = isinstance(_factors, (list, tuple)) and any(
                isinstance(f, str) and "concentration" in f
                for f in _factors)
            if already:
                notes.append("AOC backing already in playbook score "
                             f"({factor})")
            else:
                total += cfg.bonus_aoc
                notes.append(f"+{cfg.bonus_aoc:g} AOC backing: {factor}")
        dv = fs.divergence
        _divs = getattr(dv, "divergences", None)
        if isinstance(_divs, (list, tuple)) and _divs:
            kinds = ",".join(sorted(
                {str(getattr(x, "kind", "?")) for x in _divs}))
            total += cfg.bonus_divergence
            notes.append(f"+{cfg.bonus_divergence:g} divergence present "
                         f"({kinds}) — energy marker, direction ignored")

    atr = _finite(getattr(s, "atr", None))
    if atr is not None and atr > 0:
        entry_ref = _finite(getattr(signal, "entry_ref", None))
        if entry_ref is None or entry_ref <= 0:
            entry_ref = _finite(getattr(s, "close", None))
        _fvgs = getattr(s, "active_fvgs", None)
        for g in _fvgs if isinstance(_fvgs, (list, tuple)) else []:
            _mid = _finite(getattr(g, "midpoint", None))
            if entry_ref is not None and entry_ref > 0 \
                    and _mid is not None \
                    and abs(_mid - entry_ref) \
                    <= cfg.magnet_tol_atr * atr:
                total += cfg.bonus_magnet
                notes.append(
                    f"+{cfg.bonus_magnet:g} imbalance magnet: unfilled FVG "
                    f"midline {_mid:.1f} within "
                    f"{cfg.magnet_tol_atr:g} ATR")
                break

    return total, notes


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
    return _signal_bonuses(cand.signal_index, cand.direction,
                           cand.outcome.signal, ctx, cfg)


def map_bonuses(cand: Candidate, pb: Playbook,
                ctx: EngineContext) -> tuple[float, list[str]]:
    """Confluence bonuses from the playbook's MEASURED context map.

    A candidate firing in one of its playbook's proven context cells
    earns the map-derived bonus.  This is where session / regime / HTF /
    phase bonuses come from — data, not priors.
    """
    hg = getattr(pb, "hunting_ground", None)
    bonuses = getattr(hg, "bonuses", None)
    if not isinstance(bonuses, dict) or not bonuses:
        return 0.0, []
    if not _index_ok(cand.signal_index,
                     len(getattr(ctx, "states", []) or [])) \
            or not _dir(cand.direction):
        return 0.0, []
    levels = context_levels(ctx.states, cand.signal_index,
                            _dir(cand.direction))
    total = 0.0
    notes: list[str] = []
    for key, bonus in bonuses.items():
        if not (isinstance(key, tuple) and len(key) == 2):
            continue
        dim, level = key
        bonus = _finite(bonus)
        if bonus is None:
            continue
        if levels.get(dim) == level:
            total += bonus
            notes.append(f"+{bonus:g} proven {dim}={level} (context map)")
    return total, notes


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
    tf = ctx.trap_features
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
    if pb_name not in _TRAP_BOOST_PLAYBOOKS:
        return 0.0, notes
    try:
        tf = ensure_trap_features(ctx)
    except Exception:
        return 0.0, notes  # trap frame unavailable: no bonus, no crash
    if not _index_ok(signal_index, len(tf)) or not _dir(direction):
        return 0.0, notes
    row = tf.iloc[signal_index]
    col = ("trap_boost_long" if _dir(direction) > 0
           else "trap_boost_short")
    try:
        _val = row[col]
    except Exception:  # noqa: BLE001 - missing trap column = no bonus
        return 0.0, notes
    if _val is True or (_finite(_val) == 1.0):
        return cfg.bonus_trap_boost, [
            f"+{cfg.bonus_trap_boost:g} trap-boost alignment "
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
    scores = getattr(table, "scores", None)
    if not isinstance(scores, dict) or not _dir(direction):
        return 0, []
    top_pct = _finite(top_pct)
    if top_pct is None or not 0 < top_pct <= 100:
        return 0, []
    n = 0
    for h in _FORECAST_HORIZONS:
        hs = scores.get(h)
        if hs is None:
            continue
        try:
            rank = hs.rank(_dir(direction), signal_index)
        except Exception:  # noqa: BLE001,S112 - unmeasured horizon
            continue
        rank = _finite(rank)
        if rank is not None and 0.0 <= rank <= 100.0 \
                and rank >= 100.0 - top_pct:
            n += 1
            notes.append(f"forecaster {getattr(hs, 'tag', h)} rank top "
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
                                  cfg.forecast_top_pct)
    if n >= 2:
        return cfg.bonus_forecast_agree, \
            [f"+{cfg.bonus_forecast_agree:g} forecaster 1d+3d agreement: "
             + ", ".join(notes)]
    if n == 1:
        return cfg.bonus_forecast_single, \
            [f"+{cfg.bonus_forecast_single:g} forecaster single horizon: "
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
    double it for the round trip.  A missing / non-positive spread
    falls back to ``cost_bps``.

    The gate NEVER raises: missing/non-finite entry
    price, missing invalidation, or ``risk <= 0`` all fail closed with
    a named reason.
    """
    entry = _finite(entry_price)
    if entry is None or entry <= 0:
        return False, "no-entry-price: entry price not a positive number"

    inv = _finite(getattr(signal, "invalidation", None))
    if inv is None or inv <= 0:
        return False, "no-invalidation: signal.invalidation missing"

    d = _dir(getattr(signal, "direction", 0))
    if not d:
        return False, ("no-direction: direction="
                       f"{getattr(signal, 'direction', 0)!r} "
                       "is not +1/-1")

    # Re-sanitize at use: a mutated cfg must not disable the
    # gate (NaN cost made every comparison False = pass).
    cost_bps = _finite(getattr(cfg, "cost_bps", None))
    if cost_bps is None or cost_bps < 0:
        cost_bps = ConfluenceConfig.cost_bps
    min_net = _finite(getattr(cfg, "min_net_tp1_r", None))
    if min_net is None:
        min_net = ConfluenceConfig.min_net_tp1_r
    cost_px = entry * cost_bps / 10000.0
    cost_src = f"cost_bps={cost_bps:g}"
    if spread_px is not None:
        spread_px = _finite(spread_px)
        if spread_px is not None and spread_px > 0:
            cost_px = spread_px
            cost_src = f"live-spread={spread_px:.2f}"
    risk = abs(entry - inv)
    if risk <= 0:
        return False, "risk<=0: entry sits exactly on the invalidation"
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
    targets = getattr(signal, "targets", None)
    if not isinstance(targets, (list, tuple)):
        targets = []
    ahead = [t for t in targets
             if _finite(t) is not None and t > 0
             and (t - entry) * d > 0]
    if ahead:
        tp1 = min(ahead, key=lambda t: abs(t - entry))
        tp1_r = (tp1 - entry) * d / risk
        tp1_src = "nearest-target"
    else:
        kind = getattr(signal, "kind", "")
        if not isinstance(kind, str):
            kind = ""
        is_fvg = (playbook == "fvg_midline") or ("choch_fvg" in kind)
        tp1_r = 2.0 if is_fvg else 1.5
        tp1_src = ("fvg-fixed-2R-fallback" if is_fvg
                   else "pine-tp1RR-default")

    # Leg 2 — TP1 net of the cost term must clear the floor (pine:
    # tp1RR - cost_px / risk >= minNetRR).
    cost_r = cost_px / risk
    net_tp1_r = tp1_r - cost_r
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
        assert risk_mode in ("enforce", "shadow")
        self.playbooks = playbooks
        self.risk = risk_guards
        self.journal = journal
        self.cfg = cfg or ConfluenceConfig()
        self.risk_mode = risk_mode

    # ------------------------------------------------------------ scoring
    def score(self, cand: Candidate, ctx: EngineContext,
              pb: Playbook) -> ScoredCandidate:
        bonus, notes = context_bonuses(cand, ctx, self.cfg)
        mb, mnotes = map_bonuses(cand, pb, ctx)
        tb, tnotes = trap_bonuses(cand.signal_index, cand.direction,
                                  pb.name, ctx, self.cfg)
        fb, fnotes = forecast_bonuses(
            cand.signal_index, cand.direction,
            getattr(ctx, "forecast_table", None), self.cfg)
        base = _finite(cand.base_score) or 0.0
        return ScoredCandidate(candidate=cand,
                               confluence=base + bonus + mb + tb + fb,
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
           playbooks without ``regime_scope``.  "hold" verdicts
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
        if hierarchy_verdict is not None:
            if not isinstance(hierarchy_verdict, dict):
                return False, "hierarchy verdict unmeasured (junk)"
            from .live.hierarchy import paper_verdict_permits
            ok, reason = paper_verdict_permits(hierarchy_verdict,
                                         signal.direction)
            if not ok:
                return False, reason
            scope = getattr(pb, "regime_scope", "trend") or "trend"
            regime = str(hierarchy_verdict.get("regime", "trend"))
            # BREAKOUT_TREND counts as TREND for scoping: trend
            # playbooks arm in the breakout direction, range
            # playbooks stop (the breakout playbook itself is
            # scope "both" and passes either way).
            effective = "trend" if regime == "breakout_trend" \
                else regime
            if scope != "both" and effective in ("trend", "range") \
                    and scope != effective:
                return False, (
                    f"regime: {pb.name} is {scope}-scoped, verdict "
                    f"is {regime} regime — no mixing")
            # Sweep confirmation: wick alone never fires.
            if getattr(pb, "requires_sweep_confirmation",
                       False) is True:
                if not _dir(signal.direction):
                    return False, "sweep_unconfirmed: no direction"
                side = "high" if _dir(signal.direction) < 0 else "low"
                confirmed = hierarchy_verdict.get(
                    "sweep_confirmed_edges")
                if not isinstance(confirmed, (list, tuple, set)):
                    confirmed = []
                if side not in confirmed:
                    return False, (
                        "sweep_unconfirmed: wick alone — awaiting "
                        "reclaim close (M15 BOS + FVG) on the "
                        f"{side} edge")
            # Edge cooldown: after a false breakout / Close-Rule
            # invalidation, no range trade on that edge for 2 H1.
            if scope == "range" and _dir(signal.direction):
                side = "high" if _dir(signal.direction) < 0 else "low"
                cooling = hierarchy_verdict.get("cooldown_edges")
                if not isinstance(cooling, (list, tuple, set)):
                    cooling = []
                if side in cooling:
                    return False, (
                        f"cooldown: {side} edge cooling after false "
                        f"breakout / invalidation — no range trade")
            # 0e. Narrative chain: a playbook with
            # requires_narrative_chain fires only with a COMPLETE
            # chain (ENTRY state at the signal's direction).  A
            # single pattern alone never trades.
            # REWORK (spec §3.3c): on the MT5 arrival path the
            # caller passes chain_required=False — the chain's
            # evaluators are reused as FUNDING-event detectors
            # (live/funding.py) and no longer permit anything.
            # The default stays True so the paper runner's
            # behaviour is bit-identical until its own migration.
            if chain_required is not False and \
                    getattr(pb, "requires_narrative_chain",
                            False) is True:
                from .live.narrative import chain_check
                narr = hierarchy_verdict.get("narrative")
                if narr is None:
                    return False, (
                        "narrative chain unproven: verdict carries "
                        "no narrative state — chain never confirmed")
                ok, why = chain_check(narr, signal.direction)
                if not ok:
                    return False, f"narrative: {why}"
        ok, reason = self._session_allowed(pb, signal.index, ctx)
        if not ok:
            return False, reason
        ok, reason = pb.check_live_signal(signal, ctx)
        if not ok:
            return False, f"required-context tripwire: {reason}"
        ok, reason = self._check_hunting_ground_signal(
            pb, signal, ctx)
        if not ok:
            return False, reason
        ok, reason = cost_gate_ok(
            signal, getattr(signal, "entry_ref", None),
            self.cfg, playbook=pb.name, spread_px=spread_px)
        if not ok:
            return False, f"cost_gate: {reason}"
        return True, ""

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
        short-circuiting (hard_line_check stops at the first
        failure and returns only a reason string) and returns one
        finding per check: ``{"check": name, "ok": bool,
        "reason": str}`` — the caller attaches the failing ones
        to the candidate's evidence and proceeds.  hard_line_check
        itself is unchanged (the native routes still gate on it).
        """
        findings: list[dict] = []
        ok, reason = self._session_allowed(pb, signal.index, ctx)
        findings.append({"check": "session_scope", "ok": ok,
                         "reason": reason})
        ok, reason = pb.check_live_signal(signal, ctx)
        findings.append({
            "check": "required_context", "ok": ok,
            "reason": (f"required-context tripwire: {reason}"
                       if not ok else "")})
        ok, reason = self._check_hunting_ground_signal(pb, signal, ctx)
        findings.append({"check": "hunting_ground", "ok": ok,
                         "reason": reason})
        ok, reason = cost_gate_ok(
            signal, getattr(signal, "entry_ref", None),
            self.cfg, playbook=pb.name, spread_px=spread_px)
        findings.append({
            "check": "cost_gate", "ok": ok,
            "reason": (f"cost_gate: {reason}" if not ok else "")})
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
        ok, reason = self._session_allowed(pb, signal.index, ctx)
        if not ok:
            return False, reason
        ok, reason = pb.check_live_signal(signal, ctx)
        if not ok:
            return False, f"required-context tripwire: {reason}"
        ok, reason = self._check_hunting_ground_signal(
            pb, signal, ctx)
        if not ok:
            return False, reason
        ok, reason = cost_gate_ok(
            signal, getattr(signal, "entry_ref", None),
            self.cfg, playbook=pb.name, spread_px=spread_px)
        if not ok:
            return False, f"cost_gate: {reason}"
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
        bonus, notes = _signal_bonuses(
            signal.index, signal.direction, signal, ctx, self.cfg)
        mb, mnotes = self._map_bonuses_signal(pb, signal, ctx)
        tb, tnotes = trap_bonuses(
            signal.index, signal.direction, pb.name, ctx, self.cfg)
        fb, fnotes = forecast_bonuses(
            signal.index, signal.direction,
            getattr(ctx, "forecast_table", None), self.cfg)
        if isinstance(hierarchy_verdict, dict):
            from .live.volume import volume_bonus
            vb, vnote = volume_bonus(hierarchy_verdict.get("volume"))
            if vb != 0.0:
                bonus += vb
                notes.append(f"{vb:+g} volume confirmation ({vnote})")
            # DXY correlation (Ghost Sentinel bands, bounded ±0.5):
            # regime health, never a gate.  None = DXY unavailable.
            from .live.dxy import dxy_bonus
            db, dnote = dxy_bonus(hierarchy_verdict.get("dxy_corr"))
            if db != 0.0:
                bonus += db
                notes.append(f"{db:+g} DXY correlation ({dnote})")
        return ((_finite(signal.score) or 0.0)
                + bonus + mb + tb + fb,
                notes + mnotes + tnotes + fnotes)

    @staticmethod
    def _session_allowed(pb: Playbook, signal_index: int,
                         ctx: EngineContext) -> tuple[bool, str]:
        """Session scope is first-class: a session-scoped playbook never
        fires outside its session.  \"any\" fires everywhere."""
        if pb.session_scope == "any":
            return True, ""
        states = getattr(ctx, "states", None)
        if not isinstance(states, (list, tuple)) \
                or not _index_ok(signal_index, len(states)):
            return False, "no chart state for session-scope check"
        sess = states[signal_index].session
        if sess != pb.session_scope:
            return False, (
                f"session_scope={pb.session_scope}: signal fired in "
                f"{sess} session")
        return True, ""

    def _check_session_scope(self, pb: Playbook, cand: Candidate,
                             ctx: EngineContext) -> tuple[bool, str]:
        return self._session_allowed(pb, cand.signal_index, ctx)

    def _check_hunting_ground_signal(self, pb: Playbook, signal,
                                     ctx: EngineContext) -> tuple[bool, str]:
        hg = getattr(pb, "hunting_ground", None)
        excluded = getattr(hg, "excluded", None)
        if not isinstance(excluded, (list, tuple, set)) \
                or not excluded:
            return True, ""
        if not _index_ok(signal.index,
                         len(getattr(ctx, "states", []) or [])) \
                or not _dir(signal.direction):
            return False, "no chart state for hunting-ground check"
        levels = context_levels(ctx.states, signal.index,
                                _dir(signal.direction))
        for _cell in excluded:
            if not (isinstance(_cell, tuple) and len(_cell) == 2):
                continue
            dim, level = _cell
            if levels.get(dim) == level:
                return False, (
                    f"outside hunting ground: {dim}={level} is excluded "
                    f"for {pb.name} (measured context map)")
        return True, ""

    def _map_bonuses_signal(self, pb: Playbook, signal,
                            ctx: EngineContext) -> tuple[float, list[str]]:
        hg = getattr(pb, "hunting_ground", None)
        bonuses = getattr(hg, "bonuses", None)
        if not isinstance(bonuses, dict) or not bonuses:
            return 0.0, []
        if not _index_ok(signal.index,
                         len(getattr(ctx, "states", []) or [])) \
                or not _dir(signal.direction):
            return 0.0, []
        levels = context_levels(ctx.states, signal.index,
                                _dir(signal.direction))
        total = 0.0
        notes: list[str] = []
        for key, bonus in bonuses.items():
            if not (isinstance(key, tuple) and len(key) == 2):
                continue
            dim, level = key
            bonus = _finite(bonus)
            if bonus is None:
                continue
            if levels.get(dim) == level:
                total += bonus
                notes.append(
                    f"+{bonus:g} proven {dim}={level} (context map)")
        return total, notes

    # -------------------------------------------------- context gates
    @staticmethod
    def _check_session_scope(pb: Playbook, cand: Candidate,
                             ctx: EngineContext) -> tuple[bool, str]:
        """Session scope is first-class: a session-scoped playbook never
        fires outside its session.  \"any\" fires everywhere."""
        if pb.session_scope == "any":
            return True, ""
        t = cand.signal_index
        states = getattr(ctx, "states", None)
        if not isinstance(states, (list, tuple)) \
                or not _index_ok(t, len(states)):
            return False, "no chart state for session-scope check"
        sess = states[t].session
        if sess != pb.session_scope:
            return False, (
                f"session_scope={pb.session_scope}: signal fired in "
                f"{sess} session")
        return True, ""

    @staticmethod
    def _check_hunting_ground(pb: Playbook, cand: Candidate,
                              ctx: EngineContext) -> tuple[bool, str]:
        """The measured hunting ground: excluded cells never fire."""
        hg = getattr(pb, "hunting_ground", None)
        excluded = getattr(hg, "excluded", None)
        if not isinstance(excluded, (list, tuple, set)) \
                or not excluded:
            return True, ""
        if not _index_ok(cand.signal_index,
                         len(getattr(ctx, "states", []) or [])) \
                or not _dir(cand.direction):
            return False, "no chart state for hunting-ground check"
        levels = context_levels(ctx.states, cand.signal_index,
                                _dir(cand.direction))
        for _cell in excluded:
            if not (isinstance(_cell, tuple) and len(_cell) == 2):
                continue
            dim, level = _cell
            if levels.get(dim) == level:
                return False, (
                    f"outside hunting ground: {dim}={level} is excluded "
                    f"for {pb.name} (measured context map)")
        return True, ""

    def _context_skip(self, rep: EngineReport, ctx: EngineContext,
                      pb: Playbook, sc: ScoredCandidate,
                      reason: str) -> None:
        """A candidate blocked by a context gate — session scope,
        setup tripwire, or hunting ground.  Loud skip: this is the
        trader's discipline (or a system bug), never a silent drop."""
        self._skip(rep, ctx, sc, "context-violation", reason)
        self.journal.log_note(
            "CONTEXT GATE — candidate blocked outside its playbook's "
            "declared context; never booked",
            playbook=pb.name, bar=sc.candidate.signal_index,
            direction=sc.candidate.direction, reason=reason,
            thesis=sc.candidate.thesis)

    # --------------------------------------------------------------- run
    def run(self, ctx: EngineContext) -> EngineReport:
        rep = EngineReport(journal_path=str(self.journal.path))
        scored: dict[str, list[ScoredCandidate]] = {}
        for pb in self.playbooks:
            kept: list[ScoredCandidate] = []
            for c in pb.candidates(ctx):
                # 1. session scope — first-class gate
                ok, reason = self._check_session_scope(pb, c, ctx)
                if not ok:
                    self._context_skip(
                        rep, ctx, pb,
                        ScoredCandidate(candidate=c,
                                        confluence=c.base_score),
                        reason)
                    continue
                # 2. setup-context tripwire — a firing outside the
                #    declared required context is a system bug
                ok, reason = pb.check_context(c, ctx)
                if not ok:
                    self._context_skip(
                        rep, ctx, pb,
                        ScoredCandidate(candidate=c,
                                        confluence=c.base_score),
                        f"SYSTEM BUG CANDIDATE: {reason}")
                    continue
                # 3. hunting ground — measured exclusions never fire
                ok, reason = self._check_hunting_ground(pb, c, ctx)
                if not ok:
                    self._context_skip(
                        rep, ctx, pb,
                        ScoredCandidate(candidate=c,
                                        confluence=c.base_score),
                        reason)
                    continue
                kept.append(self.score(c, ctx, pb))
            scored[pb.name] = kept
        rep.scored = scored

        live_cands = [sc for pb in self.playbooks if pb.live
                      for sc in scored[pb.name]
                      if sc.candidate.base_score >= pb.live_threshold]
        rep.live_outcomes = self._run_live_book(ctx, live_cands, rep)
        rep.live_metrics = book_metrics(rep.live_outcomes, ctx.years)

        for pb in self.playbooks:
            if pb.live:
                continue
            outs = [sc.candidate.outcome for sc in scored[pb.name]]
            book = self._greedy(outs, 0.0)
            rep.shadow[pb.name] = {
                "book": book_metrics(book, ctx.years),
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
        depends on it)."""
        if _finite(threshold) is None:
            threshold = float("inf")
        book: list[Outcome] = []
        free_from = -1
        for o in sorted(outcomes, key=lambda x: x.signal.index):
            if (_finite(o.signal.score) is None
                    or o.signal.score < threshold):
                continue
            if o.signal.index < free_from:
                continue
            book.append(o)
            free_from = o.exit_index
        return book

    def _run_live_book(self, ctx: EngineContext,
                       live_cands: list[ScoredCandidate],
                       rep: EngineReport) -> list[Outcome]:
        # Same-bar conflicts (two playbooks, one bar) resolve to the
        # higher confluence — the trader takes the better setup.
        ordered = sorted(live_cands,
                         key=lambda sc: (sc.candidate.signal_index,
                                         -sc.confluence))
        book: list[Outcome] = []
        free_from = -1
        balance = ctx.start_balance
        for sc in ordered:
            cand = sc.candidate
            o = cand.outcome
            if o.signal.score < self._live_threshold_for(cand.playbook):
                continue
            if cand.signal_index < free_from:
                self._skip(rep, ctx, sc, "position-lock",
                           "already in a position from "
                           f"{book[-1].signal.kind if book else '?'}")
                continue
            risk_money = 0.01 * balance
            decision = self.risk.check_new_trade(
                balance=balance, open_risk_money=0.0,
                new_risk_money=risk_money, open_count=0)
            rep.risk_log.append({
                "bar": cand.signal_index, "playbook": cand.playbook,
                "allowed": decision.allowed
                if self.risk_mode == "enforce" else True,
                "risk_would_allow": decision.allowed,
                "reason": decision.reason,
                "mode": self.risk_mode,
            })
            if self.risk_mode == "enforce" and not decision.allowed:
                self._skip(rep, ctx, sc, "risk",
                           f"risk gate denied: {decision.reason}")
                continue
            if self.risk_mode == "shadow" and not decision.allowed:
                self.journal.log_note(
                    "risk would have blocked this trade in live mode",
                    playbook=cand.playbook, bar=cand.signal_index,
                    reason=decision.reason)
            self._journal_open(ctx, sc, risk_money)
            book.append(o)
            free_from = o.exit_index
            pnl_money = o.r_net * risk_money
            balance = balance * (1.0 + o.r_net * 0.01)
            self.risk.record_outcome(pnl_money, balance)
            self._journal_close(ctx, sc, pnl_money)
        return book

    def _live_threshold_for(self, playbook_name: str) -> float:
        for pb in self.playbooks:
            if pb.name == playbook_name:
                return pb.live_threshold
        return 60.0

    # ------------------------------------------------------------ journal
    def _journal_open(self, ctx: EngineContext, sc: ScoredCandidate,
                      risk_money: float) -> None:
        cand, o, sig = sc.candidate, sc.candidate.outcome, \
            sc.candidate.outcome.signal
        s = ctx.states[cand.signal_index] \
            if cand.signal_index < len(ctx.states) else None
        phase = getattr(getattr(s.features, "phase", None), "phase",
                        "unknown") if s is not None and s.features \
            else "unknown"
        entry = ctx.df["open"].to_numpy()[o.entry_index] \
            if o.entry_index < len(ctx.df) else float("nan")
        self.journal.log_open(
            alert_id=f"cfx-{cand.playbook}-{cand.signal_index}",
            instrument=ctx.instrument, mode="swing",
            playbook=cand.playbook, phase=str(phase),
            direction=cand.direction, score=sc.confluence,
            source="confluence-engine", ticket=None, entry=float(entry),
            stop=float(sig.invalidation), volume=0.0,
            risk_money=float(risk_money),
            factors=[cand.thesis, f"base {cand.base_score:.1f}",
                     f"confluence {sc.confluence:.1f}"] + sc.bonuses,
            risk_atr=(abs(float(entry) - float(sig.invalidation)) / s.atr
                      if s is not None and s.atr else None))

    def _journal_close(self, ctx: EngineContext, sc: ScoredCandidate,
                       pnl_money: float) -> None:
        o = sc.candidate.outcome
        exit_px = ctx.df["close"].to_numpy()[o.exit_index] \
            if o.exit_index < len(ctx.df) else float("nan")
        self.journal.log_close(
            alert_id=f"cfx-{sc.candidate.playbook}-"
                     f"{sc.candidate.signal_index}",
            exit_price=float(exit_px), reason=o.exit_reason,
            pnl_money=float(pnl_money), r_net=o.r_net,
            hold_bars=o.hold_bars, partial_taken=o.partial_taken)

    def _journal_shadow(self, ctx: EngineContext,
                        sc: ScoredCandidate) -> None:
        cand = sc.candidate
        self.journal.log_note(
            "shadow candidate graded (paper only — not in live P&L)",
            playbook=cand.playbook, bar=cand.signal_index,
            direction=cand.direction, base_score=cand.base_score,
            confluence=sc.confluence, r_net=cand.r_net,
            exit_reason=cand.outcome.exit_reason,
            thesis=cand.thesis, bonuses=sc.bonuses)

    def _skip(self, rep: EngineReport, ctx: EngineContext,
              sc: ScoredCandidate, reason: str, detail: str) -> None:
        rep.skips[reason] = rep.skips.get(reason, 0) + 1
        self.journal.log_skip(
            alert_id=f"cfx-{sc.candidate.playbook}-"
                     f"{sc.candidate.signal_index}",
            instrument=ctx.instrument, mode="swing",
            direction=sc.candidate.direction, score=sc.confluence,
            playbook=f"{sc.candidate.playbook} (skipped: {reason} — "
                     f"{detail})")
