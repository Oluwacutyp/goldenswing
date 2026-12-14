"""Setup validity as continuous re-judgment (owner, 2026-12-12).

The old shape killed setups by the clock: a pending limit died
after ``pending_expiry_bars`` H1 bars, a refused opportunity
after a 6-bar window or 3 re-evaluations, a tracked setup at
``expiry_ts``, an armed touch at its TTL.  The owner killed that
shape twice over:

1. "You use conviction — is the signal still valid, is the
   setup still valid, that's how you know what expires and what
   stays.  A setup could take three days before price arrives
   at the pending limit and still be valid; cancelling after
   four H1 bars makes no sense."
2. "There could be different reasons for things to stay valid —
   are you telling me you know every single reason a setup
   would stay valid?"  A fixed invalidation checklist is the
   same flaw in new clothes.

So validity here is NOT a rule list and NOT a clock.  It is a
conviction state, re-judged every bar against the full current
context:

- Evidence producers read the present market (bias alignment,
  structure, opposing displacement, level/zone integrity,
  distance and approach character, session, volatility,
  playbook re-score, regime, absorption, ...) and each emits a
  signed reading in [-1, +1]: + supports the setup, - argues
  against it, 0 / absent is neutral.  The producer registry is
  OPEN — ``register_producer`` adds a reason a setup can stay
  valid or die; nobody claims the shipped set is exhaustive.
  Named conditions (level break, bias flip, zone consumed)
  are evidence inputs with weights, never branches.
- The judge folds the evidence into a log-odds conviction
  state with memory: conviction moves with the evidence,
  drifts back toward the setup's own prior when the evidence
  is neutral, and collapses when the evidence turns.  Time
  alone never kills: age is recorded as evidence with value
  exactly 0.  A setup whose context stays neutral or
  supportive lives three days or three weeks; a setup whose
  context turns dies the bar the conviction collapses — which
  can be earlier than any bar-count expiry would have fired.
- Overwhelming facts (a close through the invalidation) enter
  as evidence with ``force`` — log-odds added directly — so
  they collapse conviction in one bar through the same
  arithmetic as everything else, journaled as the evidence
  that did it, not as a special-case rule.
- Every re-judgment returns the movers: the evidence items
  that actually moved conviction, with their contributions.
  Kill/keep decisions journal those movers verbatim.
- Outcomes feed back: when a setup resolves (a kept setup
  fills and wins/loses; a killed setup's counterfactual
  resolves target-first or invalidation-first), the evidence
  weights learn by online logistic gradient — evidence that
  argued for setups that proved valid gains weight, evidence
  that argued wrong loses it.  Weights are bounded and
  persisted; the learning is journaled by the caller.

The kill floor is a conviction level, pre-declared
(``KILL_CONVICTION``), not a tuned bar count.  Sensitivity to
it is measured in ``scripts/validity_replay.py`` with labelled
variants; the floor itself is doctrine (below ~1/3 conviction
the setup is more likely dead than alive), not a fit.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

#: Conviction below this = the setup is dead.  Doctrine, not a
#: fit: at 0.35 the evidence says the setup is roughly twice as
#: likely dead as alive.
KILL_CONVICTION = 0.35

#: Log-odds memory: each bar keeps this fraction of the state
#: and the rest decays toward neutral (0), NOT back to the
#: prior — the prior is the starting belief, not perpetual
#: evidence re-arguing every bar.  Neutral context therefore
#: holds conviction near 0.5 (alive) forever, while sustained
#: contrary evidence collapses it regardless of how strong
#: the setup looked at placement.
DECAY = 0.55

#: How hard one bar's evidence moves log-odds.  The update is
#: GAIN * sum(w*v) / sqrt(sum(w)): evidence accumulates (many
#: readings arguing the same way move conviction more than one
#: — a plain mean would let weak neutral readings dilute a
#: strong contrary context into never killing anything), with
#: sqrt damping so producer count alone cannot dominate.
GAIN = 0.45

#: Weight bounds for learning: evidence can fade toward
#: irrelevance or grow to dominance, never flip sign (a
#: producer's semantics are its sign; magnitude is learned).
WEIGHT_MIN = 0.05
WEIGHT_MAX = 4.0

#: Online learning rate for outcome feedback.
LEARN_LR = 0.03

#: Force is log-odds for overwhelming facts (breach = -4);
#: clamp so one corrupt reading cannot pin conviction forever.
FORCE_MAX = 10.0


def _fin(v):
    """Finite real or None.  Bool/string/None are not readings
    (True fabricated +1 support; "false" is not a number)."""
    tv = type(v)
    if tv is float:
        return v if math.isfinite(v) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)  # float(10**400) raises OverflowError
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _pos(v):
    f = _fin(v)
    return f if f is not None and 0 < f <= 1e15 else None


def _evidence_items(evidence) -> list:
    """Evidence as a bounded list.  A generator is a real
    snapshot shape — silently dropping it kept a setup alive
    through a force-kill reading (census3).  Strings/dicts
    are not evidence; the cap bounds a runaway iterable."""
    if isinstance(evidence, (str, bytes, dict)) \
            or evidence is None:
        return []
    try:
        return list(evidence)[:10000]
    except TypeError:
        return []


def _dir(v):
    f = _fin(v)
    return int(f) if f in (1.0, -1.0) else None


def _count(v):
    """Exact non-negative count or None (1.9/True/"3" refuse)."""
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v if 0 <= v <= 10 ** 9 else None


def _atr(ctx):
    """ATR scale: absent/zero keeps the historical 1.0 unit;
    present-but-corrupt (NaN/inf/negative/bool/string) is
    absent evidence — negative ATR fabricated +8 force."""
    raw = ctx.get("atr")
    if raw is None:
        return 1.0
    f = _fin(raw)
    if f is None or f < 0:
        return None
    return f or 1.0


def _sigmoid(x: float) -> float:
    from ..finite import finite_or
    x = finite_or(x, 0.0)
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def _logit(p: float) -> float:
    from ..finite import clamp_finite
    p = clamp_finite(p, 0.05, 0.95, 0.5)
    return math.log(p / (1.0 - p))


@dataclass(frozen=True)
class Evidence:
    """One signed reading of the current context.

    ``value`` in [-1, +1] (+ supports the setup).  ``force``
    is log-odds added directly for overwhelming facts; it is
    still evidence — weighted, journaled, and learnable in
    magnitude via the same weight — never a rule branch.
    """

    name: str
    value: float
    detail: str = ""
    force: float = 0.0

    def __post_init__(self) -> None:
        # Fast path: already-sound reading (the live shape) —
        # identical outcome to the validation below.
        if (type(self.name) is str and self.name
                and type(self.detail) is str
                and type(self.value) is float
                and -1.0 <= self.value <= 1.0
                and type(self.force) is float
                and -FORCE_MAX <= self.force <= FORCE_MAX):
            return
        # A corrupt reading is no reading: neutral, never
        # support (True/NaN silently yielded +1.0) and never
        # a kill (junk force).  Name/detail are journal text.
        object.__setattr__(
            self, "name",
            self.name if isinstance(self.name, str) and self.name
            else "unknown")
        object.__setattr__(
            self, "detail",
            self.detail if isinstance(self.detail, str) else "")
        v = _fin(self.value)
        object.__setattr__(
            self, "value",
            max(-1.0, min(1.0, v)) if v is not None else 0.0)
        f = _fin(self.force)
        object.__setattr__(
            self, "force",
            max(-FORCE_MAX, min(FORCE_MAX, f))
            if f is not None else 0.0)


#: Starting weights: research priors, replaced by learned
#: weights as outcomes accumulate.  A producer not listed here
#: starts at 1.0 — new reasons enter at full voice and earn or
#: lose weight from outcomes, they are not pre-muted.
DEFAULT_WEIGHTS: dict[str, float] = {
    "bias_alignment": 1.2,
    "structure": 1.0,
    "opposing_displacement": 1.0,
    "level_integrity": 1.4,
    "invalidation_breach": 1.0,
    "distance_approach": 0.9,
    "session": 0.4,
    "volatility": 0.5,
    "rescore": 1.2,
    "regime": 1.0,
    "absorption": 0.8,
    "zone_consumption": 0.9,
    "liquidity": 0.8,
    "age": 0.0,
}


@dataclass
class EvidenceWeights:
    """Learnable evidence magnitudes, persisted by the caller."""

    weights: dict = field(
        default_factory=lambda: dict(DEFAULT_WEIGHTS))
    outcomes: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.weights, dict):
            self.weights = dict(DEFAULT_WEIGHTS)
        if _count(self.outcomes) is None:
            self.outcomes = 0

    def weight(self, name: str) -> float:
        if name == "age":
            return 0.0  # time never argues, whatever persisted
        if not isinstance(name, str) or not isinstance(
                self.weights, dict):
            return 1.0
        raw = self.weights.get(name, 1.0)
        if type(raw) is float and math.isfinite(raw):
            return max(WEIGHT_MIN, min(WEIGHT_MAX, raw))
        w = _fin(raw)
        if w is None:
            return 1.0  # corrupt weight = plain voice, not max
        return max(WEIGHT_MIN, min(WEIGHT_MAX, w))

    def learn(self, evidence: list, *, conviction: float,
              outcome_valid: bool,
              lr: float = LEARN_LR) -> dict:
        """Online logistic gradient from one resolved outcome.

        ``evidence`` is the snapshot that produced
        ``conviction``; ``outcome_valid`` is what actually
        happened (the setup proved valid or it did not).
        Evidence that argued the right way gains magnitude;
        evidence that argued wrong loses it.  Returns the
        per-name deltas actually applied (journaled).
        """
        # Exact shapes only: outcome "false" taught as valid,
        # lr NaN/inf slammed weights to the cap, negative lr
        # taught backwards.  Any of those = no measurement.
        if not isinstance(outcome_valid, bool):
            return {}
        rate = _fin(lr)
        if rate is None or not 0.0 < rate <= 1.0:
            return {}
        conv = _fin(conviction)
        if conv is None:
            return {}
        conv = max(0.0, min(1.0, conv))
        err = (1.0 if outcome_valid else 0.0) - conv
        # One producer, one voice per outcome: duplicate
        # readings of the same name average into a single
        # step, so the journaled delta is the delta applied.
        items = _evidence_items(evidence)
        if not items:
            return {}
        by_name: dict[str, list[float]] = {}
        for ev in items:
            name = getattr(ev, "name", None)
            if not isinstance(name, str) or name == "age":
                continue  # time never learns a voice
            value = _fin(getattr(ev, "value", None))
            if value is None:
                continue
            by_name.setdefault(name, []).append(
                max(-1.0, min(1.0, value)))
        if not by_name:
            return {}  # nothing learnable: no outcome counted
        deltas: dict[str, float] = {}
        for name, values in by_name.items():
            w = self.weight(name)
            step = rate * err * (sum(values) / len(values))
            new = max(WEIGHT_MIN, min(WEIGHT_MAX, w + step))
            if new != w:
                self.weights[name] = new
                deltas[name] = round(new - w, 4)
        self.outcomes = (_count(self.outcomes) or 0) + 1
        return deltas

    def to_dict(self) -> dict:
        # Persist only clamped finite weights: a poisoned
        # in-memory dict must not write NaN/extremes to disk
        # for the next restart to inherit.
        return {
            "weights": {k: self.weight(k)
                        for k in self.weights
                        if isinstance(k, str) and k},
            "outcomes": _count(self.outcomes) or 0}

    @classmethod
    def from_dict(cls, d: dict | None) -> EvidenceWeights:
        """Total: ANY persisted shape loads to sane weights.

        A list state, a list ``weights``, a string/NaN
        ``outcomes`` used to raise here — the runner caught it
        and silently fell back to priors, discarding every
        learned weight for one corrupt field."""
        if not isinstance(d, dict) or not d:
            return cls()
        w = dict(DEFAULT_WEIGHTS)
        raw = d.get("weights")
        if isinstance(raw, dict):
            for k, v in list(raw.items())[:1000]:
                if not isinstance(k, str) or not k \
                        or len(k) > 128:
                    continue
                fv = _fin(v)
                if fv is None:
                    continue  # keep default; NaN is not dominance
                w[k] = (0.0 if k == "age" else
                             max(WEIGHT_MIN,
                                 min(WEIGHT_MAX, fv)))
        outcomes = d.get("outcomes")
        if isinstance(outcomes, bool) or not isinstance(
                outcomes, int) or outcomes < 0:
            outcomes = 0
        return cls(weights=w, outcomes=outcomes)

@dataclass
class ValidityState:
    """One setup's living conviction.

    ``prior`` is the setup's own starting conviction (from its
    decision score / calibrated conviction at placement);
    neutral evidence decays the state toward 0.5 — alive
    indefinitely, never aged out.
    """

    prior: float = 0.6
    log_odds: float | None = None
    bars_judged: int = 0
    last_evidence: list = field(default_factory=list)
    last_movers: list = field(default_factory=list)
    history: list = field(default_factory=list)

    def __post_init__(self) -> None:
        prior = _fin(self.prior)
        self.prior = (min(0.95, max(0.05, prior))
                      if prior is not None and 0.0 < prior < 1.0
                      else 0.6)
        lo = _fin(self.log_odds)
        self.log_odds = (max(-20.0, min(20.0, lo))
                         if lo is not None
                         else _logit(self.prior))
        if _count(self.bars_judged) is None:
            self.bars_judged = 0
        if not isinstance(self.last_evidence, list):
            self.last_evidence = []
        if not isinstance(self.last_movers, list):
            self.last_movers = []
        if not isinstance(self.history, list):
            self.history = []

    @property
    def conviction(self) -> float:
        lo = _fin(self.log_odds)
        return _sigmoid(max(-20.0, min(20.0, lo))
                        if lo is not None else _logit(self.prior))

    @property
    def alive(self) -> bool:
        return self.conviction >= KILL_CONVICTION

    @classmethod
    def from_score(cls, score: float | None) -> ValidityState:
        """Prior from a 0-100 decision score; unmeasured setups
        start at a plain 0.6 — placed, therefore believed, but
        not strongly."""
        s = _fin(score)
        if s is None or s <= 0:
            return cls()
        return cls(prior=min(0.9, max(0.4, s / 100.0)))

    def to_dict(self) -> dict:
        return {
            "prior": round(self.prior, 4),
            "conviction": round(self.conviction, 4),
            "log_odds": round(_fin(self.log_odds) or 0.0, 4),
            "bars_judged": _count(self.bars_judged) or 0,
            "alive": bool(self.alive),
            "movers": list(self.last_movers),
        }


@dataclass
class Verdict:
    conviction: float
    alive: bool
    movers: list          # [{name, value, weight, contribution, detail}]
    evidence: list        # the Evidence snapshot judged
    detail: str

    def __post_init__(self) -> None:
        conv = _fin(self.conviction)
        self.conviction = (max(0.0, min(1.0, conv))
                           if conv is not None else 0.0)
        # Alive is derived, never asserted over a corrupt
        # conviction (NaN + alive=True journaled a keep).
        self.alive = self.conviction >= KILL_CONVICTION
        if not isinstance(self.movers, (list, tuple)):
            self.movers = []
        if not isinstance(self.evidence, (list, tuple)):
            self.evidence = []
        if not isinstance(self.detail, str):
            self.detail = ""

    def _sound_movers(self) -> list:
        out = []
        for m in self.movers if isinstance(
                self.movers, (list, tuple)) else []:
            if not isinstance(m, dict):
                continue
            # Fast path: mover already in sound shape (the
            # rejudge-built shape) — validation below is the
            # identity on it; callers only read.
            _c = m.get("contribution")
            _v = m.get("value")
            _w = m.get("weight")
            if (type(_c) is float and math.isfinite(_c)
                    and type(_v) is float and math.isfinite(_v)
                    and type(_w) is float and math.isfinite(_w)
                    and _w != 0.0
                    and type(m.get("name")) is str
                    and type(m.get("detail")) is str):
                out.append(m)
                continue
            contrib = _fin(m.get("contribution"))
            value = _fin(m.get("value"))
            if contrib is None or value is None:
                continue
            out.append({**m, "contribution": contrib,
                        "value": value,
                        "name": m.get("name")
                        if isinstance(m.get("name"), str)
                        else "unknown",
                        "weight": _fin(m.get("weight")) or 0.0,
                        "detail": m.get("detail")
                        if isinstance(m.get("detail"), str)
                        else ""})
        return out

    def kill_detail(self) -> str:
        """The journal line for a kill: the actual evidence."""
        neg = [m for m in self._sound_movers()
               if m["contribution"] < 0]
        neg.sort(key=lambda m: m["contribution"])
        bits = "; ".join(
            f"{m['name']} {m['value']:+.2f} (w{m['weight']:.2f})"
            + (f" — {m['detail']}" if m["detail"] else "")
            for m in neg[:4])
        return (f"conviction collapsed to "
                f"{self.conviction:.2f} (< {KILL_CONVICTION}): "
                f"{bits or 'no single mover — sustained drift'}")

    def keep_detail(self) -> str:
        pos = [m for m in self._sound_movers()
               if m["contribution"] > 0]
        pos.sort(key=lambda m: -m["contribution"])
        bits = "; ".join(
            f"{m['name']} {m['value']:+.2f}"
            for m in pos[:3])
        return (f"conviction {self.conviction:.2f} holds"
                + (f" on {bits}" if bits else " (neutral context)"))

    def weakest(self) -> str:
        """What is currently arguing hardest against the setup —
        the honest 'what would kill it' for /status: the live
        weakest evidence, not an exhaustive list."""
        neg = [m for m in self._sound_movers()
               if m["contribution"] < 0]
        if not neg:
            return "nothing arguing against it right now"
        neg.sort(key=lambda m: m["contribution"])
        m = neg[0]
        return (f"{m['name']} {m['value']:+.2f}"
                + (f" — {m['detail']}" if m["detail"] else ""))


def rejudge(state: ValidityState, evidence: list,
            weights: EvidenceWeights) -> Verdict:
    """One bar's re-judgment.  Pure arithmetic, no branches on
    condition names: every reading argues through its weight."""
    # One producer, one voice: duplicate readings of the same
    # name (producer + caller extra, double gather) average
    # into a single reading instead of amplifying.
    if not isinstance(weights, EvidenceWeights):
        weights = EvidenceWeights()
    if not isinstance(state, ValidityState):
        state = ValidityState()
    by_name: dict[str, list] = {}
    for ev in _evidence_items(evidence):
        if isinstance(ev, Evidence):
            by_name.setdefault(ev.name, []).append(ev)
    # Value averages (one voice); force takes the strongest
    # reading — averaging diluted a breach force-kill with a
    # neutral duplicate of the same producer.
    # Singleton names reuse the reading itself: average of
    # one is itself, detail/force identical — only duplicate
    # names mint a merged Evidence.
    evidence = [
        evs[0] if len(evs) == 1 else
        Evidence(name,
                 sum(e.value for e in evs) / len(evs),
                 next((e.detail for e in evs if e.detail), ""),
                 max(evs, key=lambda e: abs(e.force)).force)
        for name, evs in by_name.items()]
    total_w = 0.0
    weighted = 0.0
    force = 0.0
    movers = []
    for ev in evidence:
        w = weights.weight(ev.name)
        contrib = w * float(ev.value)
        total_w += w
        weighted += contrib
        f = w * float(ev.force)
        force += f
        movers.append({
            "name": ev.name, "value": round(float(ev.value), 3),
            "weight": round(w, 3),
            "contribution": round(contrib + f, 4),
            "detail": ev.detail})
    accum = (weighted / math.sqrt(total_w)
             if total_w > 0 else 0.0)
    lo = _fin(state.log_odds)
    state.log_odds = max(-20.0, min(20.0, (
        DECAY * (lo if lo is not None else _logit(state.prior))
        + GAIN * accum + force)))
    state.bars_judged = (_count(state.bars_judged) or 0) + 1
    state.last_evidence = list(evidence)
    movers.sort(key=lambda m: -abs(m["contribution"]))
    state.last_movers = movers
    conv = state.conviction
    verdict = Verdict(
        conviction=conv, alive=conv >= KILL_CONVICTION,
        movers=movers, evidence=list(evidence), detail="")
    verdict.detail = (verdict.keep_detail() if verdict.alive
                      else verdict.kill_detail())
    if not isinstance(state.history, list):
        state.history = []
    state.history.append({
        "bars_judged": state.bars_judged,
        "conviction": round(conv, 4),
        "alive": verdict.alive,
        "top_mover": movers[0]["name"] if movers else None})
    if len(state.history) > 200:
        state.history = state.history[-200:]
    return verdict


# ------------------------------------------------------- evidence producers
# Open registry: a producer reads the context dict and returns
# Evidence or None (abstain).  Registering a new producer is
# adding a new reason a setup can live or die — the shipped set
# is a starting vocabulary, never claimed exhaustive.
#
# Context contract (all optional except direction/level):
#   direction: +1/-1        level: entry price
#   invalidation: float     zone: (bottom, top) | None
#   target: float | None    atr: float (entry-clock Wilder ATR)
#   frames: {tf: {"open","high","low","close": array-like,
#                 "hour": array-like | None}}  last bar = closed
#   entry_tf: str           price: float (last close/mid)
#   current_score, score_floor, placed_score
#   regime_direction: int   age_bars: int (evidence only)
#   bars_in_zone: int       touches: int (zone penetrations)
#   extra: list[Evidence]   caller-supplied readings

_PRODUCERS: list = []


def register_producer(fn):
    if callable(fn):
        _PRODUCERS.append(fn)
    return fn


def producers() -> list:
    return list(_PRODUCERS)


def gather_evidence(ctx: dict) -> list:
    """Every registered producer reads the current context.
    A producer that crashes abstains — a failed read is not
    evidence against the setup."""
    if not isinstance(ctx, dict):
        return []
    out: list = []
    for fn in tuple(_PRODUCERS):
        try:
            ev = fn(ctx)
        except Exception:  # noqa: BLE001 — producer abstains;
            # a crashed read is not evidence against the setup
            ev = None
        if isinstance(ev, Evidence):
            out.append(ev)
    extra = ctx.get("extra")
    out.extend(e for e in _evidence_items(extra)
               if isinstance(e, Evidence))
    return out


def _arr(frame: dict, key: str):
    """Sound price array or absent: one corrupt bar (NaN/inf/
    negative/bool/string) voids the read — an inf close read
    as full bias support, a NaN high as neutral structure."""
    v = frame.get(key) if isinstance(frame, dict) else None
    if v is None or isinstance(v, (str, bytes, dict)):
        return None
    try:
        vals = [_pos(x) for x in v]
    except TypeError:
        return None
    if not vals or any(x is None for x in vals):
        return None
    return vals


def _frames(ctx: dict) -> dict:
    f = ctx.get("frames")
    return f if isinstance(f, dict) else {}


def _ema(vals: list, n: int) -> float | None:
    if not vals or len(vals) < 5:
        return None
    k = 2.0 / (min(n, len(vals)) + 1.0)
    e = vals[0]
    for v in vals[1:]:
        e = v * k + e * (1.0 - k)
    return e


@register_producer
def _bias_alignment(ctx: dict):
    """Higher-TF bias vs the setup's direction, graded per TF:
    price vs EMA200 and EMA50-vs-EMA200 on D1/H4/H1."""
    frames = _frames(ctx)
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    # HTF only: entry-TF bias deteriorates precisely as price
    # pulls back into a resting limit — that deterioration is
    # the fill mechanism, not the thesis dying.  The thesis
    # lives on D1/H4.
    reads = []
    for tf, w in (("D1", 1.0), ("H4", 0.8)):
        closes = _arr(frames.get(tf) or {}, "close")
        if not closes or len(closes) < 30:
            continue
        e50 = _ema(closes, 50)
        e200 = _ema(closes, 200)
        if e50 is None or e200 is None:
            continue
        atr = _atr(ctx)
        if atr is None:
            return None
        pos = max(-1.0, min(1.0, (closes[-1] - e200) / (2.0 * atr)))
        trend = max(-1.0, min(1.0, (e50 - e200) / (2.0 * atr)))
        reads.append((w, d * (0.6 * pos + 0.4 * trend), tf))
    if not reads:
        return None
    val = sum(w * v for w, v, _ in reads) / sum(
        w for w, _, _ in reads)
    detail = ", ".join(f"{tf} {v:+.2f}" for _, v, tf in reads)
    return Evidence("bias_alignment", val, detail)


@register_producer
def _structure(ctx: dict):
    """Recent swing structure on H4 (the thesis clock): HH/HL
    argues for longs, LH/LL against — graded by swing
    progression.  Entry-clock structure against the setup is
    the pullback that fills a resting limit, not evidence the
    thesis died."""
    frames = _frames(ctx)
    tf = "H4" if frames.get("H4") else str(
        ctx.get("entry_tf") or "H1")
    frame = frames.get(tf) or frames.get("H1") or {}
    highs, lows = _arr(frame, "high"), _arr(frame, "low")
    if not highs or not lows or len(highs) < 40 \
            or len(highs) != len(lows):
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    window = 60
    h, l = highs[-window:], lows[-window:]
    # Swing extremes in thirds: progression of highs and lows.
    n = len(h)
    thirds = [(h[i * n // 3:(i + 1) * n // 3],
               l[i * n // 3:(i + 1) * n // 3]) for i in range(3)]
    hh = [max(t[0]) for t in thirds]
    ll = [min(t[1]) for t in thirds]
    atr = _atr(ctx)
    if atr is None:
        return None
    high_prog = (hh[2] - hh[0]) / (2.0 * atr)
    low_prog = (ll[2] - ll[0]) / (2.0 * atr)
    val = max(-1.0, min(1.0, d * 0.5 * (high_prog + low_prog)))
    return Evidence(
        "structure", val,
        f"{tf} swing highs {hh[0]:.0f}->{hh[2]:.0f}, "
        f"lows {ll[0]:.0f}->{ll[2]:.0f}")


@register_producer
def _opposing_displacement(ctx: dict):
    """Displacement character on recent entry-clock bars.
    For a resting LIMIT, displacement toward the level is
    liquidity arriving — the fill mechanism, mildly supportive;
    what argues against is displacement that has already
    carried price through the level (level_integrity's read).
    For a STOP (breakout) pending, displacement in the setup's
    direction is the trigger forming; against it, the breakout
    is failing.  ``kind`` in ctx selects the reading; absent
    kind reads as limit (the resting-order default)."""
    frames = _frames(ctx)
    tf = str(ctx.get("entry_tf") or "H1")
    frame = frames.get(tf) or frames.get("H1") or {}
    o, c = _arr(frame, "open"), _arr(frame, "close")
    if not o or not c or len(c) < 6 or len(o) != len(c):
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    atr = _atr(ctx)
    if atr is None:
        return None
    bodies = [(c[i] - o[i]) / atr for i in range(len(c) - 5, len(c))]
    # Signed displacement in the setup's direction, recent
    # bars weighted heavier; opposing displacement is negative.
    wsum = sum(1.0 + 0.5 * i for i in range(len(bodies)))
    disp = sum(b * (1.0 + 0.5 * i)
               for i, b in enumerate(bodies)) / wsum
    if str(ctx.get("kind") or "limit") == "stop":
        val = max(-1.0, min(1.0, d * disp))
    else:
        # Toward the level = against direction for a limit.
        val = max(-1.0, min(1.0, -0.5 * d * disp))
    return Evidence(
        "opposing_displacement", val,
        f"last-5 {tf} bodies net {disp:+.2f} ATR "
        f"({ctx.get('kind') or 'limit'} reading)")


@register_producer
def _invalidation_breach(ctx: dict):
    """A close through the invalidation: overwhelming evidence.
    It enters with force so conviction collapses this bar —
    through the same arithmetic, journaled as evidence."""
    inv = _pos(ctx.get("invalidation"))
    price = _pos(ctx.get("price"))
    if inv is None or price is None:
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    atr = _atr(ctx)
    if atr is None:
        return None
    level = _pos(ctx.get("level"))
    if level is not None and (level - inv) * d <= 0:
        return None  # invalidation not on the loss side
    through = (inv - price) * d  # >0 = breached
    if through <= 0:
        # Traded through intraday but closed back: the
        # invalidation was touched by the market — strong
        # evidence against, mitigated by the close-back.
        frames = _frames(ctx)
        frame = frames.get(str(ctx.get("entry_tf") or "H1")) \
            or {}
        lows = _arr(frame, "low")
        highs = _arr(frame, "high")
        extreme = (lows[-1] if d > 0 and lows else
                   highs[-1] if d < 0 and highs else None)
        if extreme is not None and \
                (inv - extreme) * d > 0:
            # Close Rule (owner 2026-10-15): a wick through
            # invalidation that closes back is a stop-hunt /
            # sweep reclaim, NOT a breach — only a CLOSE
            # beyond invalidates.  Graded mild evidence by
            # depth, never a force kill.
            depth = (inv - extreme) * d / atr
            return Evidence(
                "invalidation_breach",
                -min(0.35, 0.1 + depth),
                f"wick through invalidation {inv:.2f} "
                f"(extreme {extreme:.2f}), closed back "
                f"{price:.2f} — sweep reclaim, "
                "close rule holds")
        # Intact is neutral, not support: evidence is centered
        # so a quiet context holds conviction at the prior
        # instead of inflating it every bar.
        dist = -through / atr
        return Evidence(
            "invalidation_breach", 0.0,
            f"invalidation {inv:.2f} intact "
            f"({dist:.1f} ATR away)")
    return Evidence(
        "invalidation_breach", -1.0,
        f"close {price:.2f} through invalidation "
        f"{inv:.2f}",
        force=-4.0)


@register_producer
def _level_integrity(ctx: dict):
    """The entry level/zone itself: a close through the zone's
    far edge, graded by how far, argues the level is consumed;
    price respecting the zone argues it still holds."""
    zone = ctx.get("zone")
    price = _pos(ctx.get("price"))
    if price is None or not isinstance(zone, (list, tuple)) \
            or len(zone) != 2:
        return None
    bottom, top = _pos(zone[0]), _pos(zone[1])
    if bottom is None or top is None or bottom >= top:
        return None  # inverted/corrupt zone is absent
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    atr = _atr(ctx)
    if atr is None:
        return None
    far = bottom if d > 0 else top
    through = (far - price) * d
    if through > 0:
        # Graded by depth: a close a hair beyond the far
        # edge is weak evidence, not a force kill — force
        # scales with penetration in ATRs.
        depth = through / atr
        val = -min(1.0, 0.1 + depth)
        return Evidence(
            "level_integrity", val,
            f"close {price:.2f} through zone far edge "
            f"{far:.2f} by {depth:.2f} ATR",
            force=-2.0 * min(1.0, depth))
    inside = bottom <= price <= top
    return Evidence(
        "level_integrity", 0.1 if inside else 0.0,
        f"zone {bottom:.2f}-{top:.2f} intact"
        + (" (price inside, respecting it)" if inside else ""))


@register_producer
def _zone_consumption(ctx: dict):
    """Repeated penetrations/touches of the zone without the
    setup firing: each test spends the level's orders."""
    touches = ctx.get("touches")
    if touches is None:
        return None
    t = _count(touches)
    if t is None:
        return None
    if t <= 0:
        return Evidence("zone_consumption", 0.0,
                        "zone untested since placement")
    val = -min(0.9, 0.25 * t)
    return Evidence("zone_consumption", val,
                    f"zone penetrated {t}x since placement")


@register_producer
def _distance_approach(ctx: dict):
    """Distance and approach character: price travelling
    toward the level in an orderly pullback supports waiting;
    price running away toward the target without filling
    (opportunity consumed) or drifting far argues against."""
    price, level = _pos(ctx.get("price")), _pos(ctx.get("level"))
    if price is None or level is None:
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    atr = _atr(ctx)
    if atr is None:
        return None
    dist = abs(price - level) / atr
    frames = _frames(ctx)
    tf = str(ctx.get("entry_tf") or "H1")
    closes = _arr(frames.get(tf) or frames.get("H1") or {},
                  "close")
    approach = 0.0
    if closes and len(closes) >= 6:
        # Movement toward the level over recent bars, in ATR.
        toward = (abs(closes[-6] - level)
                  - abs(closes[-1] - level)) / atr
        approach = max(-1.0, min(1.0, toward))
    target = _pos(ctx.get("target"))
    consumed = 0.0
    if target is not None and (target - level) * d > 0:
        # Price already travelled most of the way to target
        # without us: the move the setup wanted is happening
        # without the fill.
        span = abs(target - level)
        if span > 0:
            travelled = (price - level) * d / span
            consumed = max(0.0, min(1.0, travelled))
    val = 0.5 * approach - 0.7 * consumed
    if dist > 3.0:
        val -= min(0.4, (dist - 3.0) / 5.0)
    return Evidence(
        "distance_approach", max(-1.0, min(1.0, val)),
        f"{dist:.1f} ATR from level, approach {approach:+.2f}, "
        f"target travelled {consumed:.0%}")


@register_producer
def _session(ctx: dict):
    """Session character: London/NY/overlap carry the flow
    that fills and follows through; off-hours argue mildly
    against a setup completing — never enough alone to kill."""
    hour = ctx.get("hour_utc")
    if hour is None:
        return None
    h = _count(hour)
    if h is None or h > 23:
        return None  # 24+ is not a wrapped session read
    if 12 <= h < 16:
        val, name = 0.5, "London/NY overlap"
    elif 7 <= h < 12:
        val, name = 0.35, "London"
    elif 16 <= h < 21:
        val, name = 0.3, "New York"
    elif 0 <= h < 7:
        val, name = -0.15, "Asia/off-hours"
    else:
        val, name = -0.25, "late NY/off-hours"
    return Evidence("session", val, name)


@register_producer
def _volatility(ctx: dict):
    """Volatility regime: expansion in the setup's direction
    supports; expansion against it argues the move is the
    other side's.  Caller supplies atr_ratio (current ATR vs
    its own recent mean) and recent signed move."""
    ratio = _pos(ctx.get("atr_ratio"))
    if ratio is None:
        return None
    move = _fin(ctx.get("recent_move_atr", 0.0))
    if move is None:
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    expansion = max(-1.0, min(1.0, ratio - 1.0))
    val = expansion * max(-1.0, min(1.0, d * move))
    return Evidence(
        "volatility", val,
        f"ATR ratio {ratio:.2f}, recent move "
        f"{move:+.2f} ATR")


@register_producer
def _rescore(ctx: dict):
    """The originating playbook re-read on current bars: still
    emitting this setup at/above its floor supports; gone or
    below floor argues against.  (This absorbs the old
    score-decay bar counter — the reading argues every bar,
    conviction decides.)"""
    if "current_score" not in ctx:
        return None
    cur = ctx.get("current_score")
    floor = _fin(ctx.get("score_floor", 0.0))
    if floor is None or floor < 0:
        return None
    if cur is None:
        return Evidence(
            "rescore", -0.7,
            "playbook no longer emits this setup at this level")
    cur = _fin(cur)
    if cur is None or cur < 0:
        return None
    if floor > 0:
        val = max(-1.0, min(1.0, (cur - floor) / max(floor, 1.0)
                            * 2.0 + 0.3))
    else:
        val = 0.3
    return Evidence(
        "rescore", val,
        f"re-scored {cur:.0f} vs floor {floor:.0f}")


@register_producer
def _regime(ctx: dict):
    """The live regime read vs the setup's direction."""
    rd = ctx.get("regime_direction")
    if rd is None:
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    rd = _fin(rd)
    if rd not in (-1.0, 0.0, 1.0):
        return None
    rd = int(rd)
    if rd == 0:
        return Evidence("regime", -0.2,
                        "regime HOLD — no directional premise")
    return Evidence(
        "regime", 0.6 if rd == d else -0.8,
        f"regime direction {rd:+d} vs setup {d:+d}")


@register_producer
def _absorption(ctx: dict):
    """Price lingering inside the zone without reacting: the
    level is being absorbed, its edge decays.  Graded by bars
    in zone — evidence that grows, not a TTL that fires."""
    bars = ctx.get("bars_in_zone")
    if bars is None:
        return None
    b = _count(bars)
    if b is None:
        return None
    if b <= 0:
        return None
    val = -min(0.9, 0.18 * b)
    return Evidence(
        "absorption", val,
        f"price in zone {b} bars without reaction")


@register_producer
def _candle_patterns(ctx: dict):
    """Candlestick evidence on the entry clock, per-timeframe
    measured weights (live/candle_evidence.py): earners argue
    for, inverts argue against, noise is absent.  Never a
    gate — one weighted read among the producers."""
    frames = _frames(ctx)
    tf = str(ctx.get("entry_tf") or "")
    frame = frames.get(tf) or {}
    o, h = _arr(frame, "open"), _arr(frame, "high")
    low, c = _arr(frame, "low"), _arr(frame, "close")
    if not o or not h or not low or not c or len(c) < 6 \
            or not (len(o) == len(h) == len(low) == len(c)):
        return None
    try:
        from ..live.candle_evidence import candle_value
        from ..live.candle_taxonomy import patterns_at
        atr = _atr(ctx)
        d = _dir(ctx.get("direction"))
        if atr is None or d is None:
            return None
        pats = patterns_at(o, h, low, c, atr, len(c) - 1)
        val, detail = candle_value(tf, pats, d)
    except Exception:  # noqa: BLE001 — read abstains on failure
        return None
    if not detail:
        return None
    return Evidence("candle_patterns", val, f"{tf}: {detail}")


@register_producer
def _age(ctx: dict):
    """Age is evidence with value exactly zero, forever.
    Recorded so the journal shows time-in-force; it never
    argues, never learns a voice, never kills."""
    age = _count(ctx.get("age_bars"))
    if age is None:
        return None
    return Evidence("age", 0.0,
                    f"{age} bars resting (evidence only)")
