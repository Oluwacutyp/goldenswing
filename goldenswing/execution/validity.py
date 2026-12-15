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
from itertools import islice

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

#: Log-odds cap.  At the old +/-20 a forged/persisted state
#: sat at conviction ~1.0 and a breach (force -4, value -1)
#: could not collapse it in one bar — the overwhelming fact
#: was arithmetically outvoted by stale certainty.  At 3.0
#: (conviction ~0.95, the prior ceiling) a breach bar lands
#: at 0.55*3 - 4 - 0.45 = -2.8: dead, same bar, always.
LOG_ODDS_MAX = 3.0

_MAX_EVIDENCE = 10000
_MAX_BARS = 10000
_MAX_NAME = 128
_MAX_DETAIL = 500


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


def _clean_text(v: str) -> str:
    """Journal text with no lone surrogates: a surrogate
    detail crashed the first strict utf-8 encode downstream
    (console/Telegram/report) — degrade at the seam."""
    if not any(0xD800 <= ord(c) <= 0xDFFF for c in v):
        return v
    from ..finite import _clean_str
    return _clean_str(v)


def _canonical_name(v) -> str:
    """One producer, one name: case/whitespace/separator
    variants are the same voice (" Age " argued with a
    learned weight; "Structure" + " structure " voted
    twice).  Junk/overlong names are the single "unknown"
    voice, never a fresh identity per forgery."""
    if type(v) is not str:
        return "unknown"
    name = "_".join(
        _clean_text(v).strip().lower().replace("-", " ").split())
    if not name or len(name) > _MAX_NAME:
        return "unknown"
    return name


def _weight_key(k):
    """Canonical weight-dict key or None: non-str/empty/
    overlong keys are dropped, never folded into the
    "unknown" producer's weight."""
    if type(k) is not str:
        return None
    name = _canonical_name(k)
    if name == "unknown" and k.strip().lower() != "unknown":
        return None
    return name


def _detail(v) -> str:
    return _clean_text(v[:_MAX_DETAIL]) if type(v) is str else ""


def _evidence_items(evidence) -> list:
    """Evidence as a bounded list.  A generator is a real
    snapshot shape — silently dropping it kept a setup alive
    through a force-kill reading (census3).  Strings/dicts
    are not evidence.  Consumption itself is bounded (the
    old ``list(evidence)[:10000]`` drained an endless stream
    before slicing), and a stream that dies mid-snapshot
    keeps the readings it already yielded — a yielded
    breach fact is not un-yielded by the crash after it."""
    if isinstance(evidence, (str, bytes, dict)) \
            or evidence is None:
        return []
    out = []
    try:
        for item in evidence:
            out.append(item)
            if len(out) >= _MAX_EVIDENCE:
                break
    except Exception:  # noqa: BLE001 — broken stream: keep
        return out      # what it yielded, never crash
    return out


def _dir(v):
    f = _fin(v)
    return int(f) if f in (1.0, -1.0) else None


def _count(v):
    """Exact non-negative count or None (1.9/True/"3" refuse)."""
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v if 0 <= v <= 10 ** 9 else None


def _atr(ctx):
    """ATR scale, or None: absent/zero/corrupt ATR abstains
    every scale read.  The historical 1.0-unit fallback
    fabricated readings in invented units (a missing ATR
    read bias/structure/distance as if ATR were $1), and
    negative ATR fabricated +8 force.  Facts that need no
    scale (a close through invalidation) do not consult
    this — corrupt ATR must never suppress them."""
    return _pos(ctx.get("atr"))


def _scaled(num: float, atr: float) -> float:
    """``num`` in ATR units, bounded finite: a subnormal ATR
    overflowed ratios to inf/nan in values and journal
    details.  Saturation at 1e6 ATRs is past every graded
    cap downstream, so no reading changes meaning."""
    try:
        ratio = num / atr
    except (ZeroDivisionError, OverflowError):
        ratio = math.inf if num > 0 else -math.inf \
            if num < 0 else 0.0
    if math.isnan(ratio):
        return 0.0
    return max(-1e6, min(1e6, ratio))


def _prior(v) -> float:
    p = _fin(v)
    return (min(0.95, max(0.05, p))
            if p is not None and 0.0 < p < 1.0 else 0.6)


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
        if (type(self.name) is str
                and self.name == _canonical_name(self.name)
                and type(self.detail) is str
                and len(self.detail) <= _MAX_DETAIL
                and self.detail == _clean_text(self.detail)
                and self.name == _clean_text(self.name)
                and type(self.value) is float
                and -1.0 <= self.value <= 1.0
                and type(self.force) is float
                and -FORCE_MAX <= self.force <= FORCE_MAX
                and not (self.name == "age"
                         and (self.value or self.force))):
            return
        # A corrupt reading is no reading: neutral, never
        # support (True/NaN silently yielded +1.0) and never
        # a kill (junk force).  The name is canonical, and
        # age argues with value/force exactly zero however
        # it is spelled or forged.
        name = _canonical_name(self.name)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "detail", _detail(self.detail))
        v = _fin(self.value)
        f = _fin(self.force)
        object.__setattr__(
            self, "value",
            0.0 if name == "age" else
            max(-1.0, min(1.0, v)) if v is not None else 0.0)
        object.__setattr__(
            self, "force",
            0.0 if name == "age" else
            max(-FORCE_MAX, min(FORCE_MAX, f))
            if f is not None else 0.0)


def _sound_evidence(ev) -> Evidence:
    """Revalidate an Evidence at the judging boundary: the
    frozen dataclass can be forged after construction
    (``object.__setattr__`` NaN value / inf force pinned
    conviction at the cap), and a subclass can lie through
    properties.  A sound reading passes through identical
    (identity preserved); anything else is rebuilt from its
    stored fields through the validating constructor."""
    if type(ev) is Evidence \
            and type(ev.name) is str \
            and ev.name == _canonical_name(ev.name) \
            and type(ev.detail) is str \
            and len(ev.detail) <= _MAX_DETAIL \
            and ev.detail == _clean_text(ev.detail) \
            and ev.name == _clean_text(ev.name) \
            and type(ev.value) is float \
            and -1.0 <= ev.value <= 1.0 \
            and type(ev.force) is float \
            and -FORCE_MAX <= ev.force <= FORCE_MAX \
            and not (ev.name == "age" and (ev.value or ev.force)):
        return ev
    try:
        fields = ev.__dict__
        return Evidence(fields.get("name"), fields.get("value"),
                        fields.get("detail"),
                        fields.get("force"))
    except Exception:  # noqa: BLE001 — unreadable = neutral
        return Evidence("unknown", 0.0)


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
        else:
            # Canonical keys, bounded, first voice wins: a
            # persisted "Structure" must be structure's weight,
            # not a second producer's.
            canon: dict[str, object] = {}
            for k, v in islice(self.weights.items(), 1000):
                name = _weight_key(k)
                if name is not None:
                    canon.setdefault(name, v)
            self.weights = canon
        if _count(self.outcomes) is None:
            self.outcomes = 0

    def weight(self, name: str) -> float:
        name = _canonical_name(name)
        if name == "age":
            return 0.0  # time never argues, whatever persisted
        # Stored fields, never properties: an uninitialized or
        # subclass-forged weights object is plain voice, and a
        # dict subclass that lies through __contains__/items
        # is snapshotted plain or abstains.
        stored = self.__dict__.get("weights") \
            if isinstance(self.__dict__, dict) else None
        if type(stored) is not dict:
            if not isinstance(stored, dict):
                return 1.0
            try:
                stored = dict(islice(stored.items(), 1000))
            except Exception:  # noqa: BLE001 — unreadable dict
                return 1.0
        if name in stored:
            raw = stored[name]
        else:
            # Forged in after construction under a variant
            # spelling: still the same producer's weight.
            raw = 1.0
            for k, v in islice(stored.items(), 1000):
                if _weight_key(k) == name:
                    raw = v
                    break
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
        if type(self.__dict__.get("weights")) is not dict:
            object.__setattr__(
                self, "weights", dict(DEFAULT_WEIGHTS))
        by_name: dict[str, list[float]] = {}
        for item in items:
            if not isinstance(item, Evidence):
                continue  # duck-typed junk teaches nothing
            ev = _sound_evidence(item)
            if ev.name == "age":
                continue  # time never learns a voice
            by_name.setdefault(ev.name, []).append(ev.value)
        if not by_name or all(
                v == 0.0 for values in by_name.values()
                for v in values):
            return {}  # nothing argued: no outcome counted
        deltas: dict[str, float] = {}
        for name, values in by_name.items():
            # Unbound: a subclass weight() must not teach.
            w = EvidenceWeights.weight(self, name)
            step = rate * err * (sum(values) / len(values))
            new = max(WEIGHT_MIN, min(WEIGHT_MAX, w + step))
            if new != w:
                self.__dict__["weights"][name] = new
                deltas[name] = round(new - w, 4)
        object.__setattr__(
            self, "outcomes",
            min(10 ** 9, (_count(
                self.__dict__.get("outcomes")) or 0) + 1))
        return deltas

    def to_dict(self) -> dict:
        # Persist only clamped finite weights: a poisoned
        # in-memory dict must not write NaN/extremes to disk
        # for the next restart to inherit.
        weights: dict[str, float] = {}
        stored = self.__dict__.get("weights") \
            if isinstance(self.__dict__, dict) else None
        if isinstance(stored, dict):
            try:
                keys = list(islice(stored, 1000))
            except Exception:  # noqa: BLE001 — unreadable dict
                keys = []
            for k in keys:
                name = _weight_key(k)
                if name is not None:
                    weights.setdefault(
                        name, EvidenceWeights.weight(self, name))
        return {"weights": weights,
                "outcomes": _count(
                    self.__dict__.get("outcomes")) or 0}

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
            seen = set()
            for k, v in islice(raw.items(), 1000):
                name = _weight_key(k)
                if name is None:
                    continue
                if name in seen:
                    continue  # one producer, one voice
                seen.add(name)
                fv = _fin(v)
                if fv is None:
                    continue  # keep default; NaN is not dominance
                w[name] = (0.0 if name == "age" else
                           max(WEIGHT_MIN,
                               min(WEIGHT_MAX, fv)))
        return cls(weights=w,
                   outcomes=_count(d.get("outcomes")) or 0)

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
        self.prior = _prior(self.prior)
        lo = _fin(self.log_odds)
        self.log_odds = (
            max(-LOG_ODDS_MAX, min(LOG_ODDS_MAX, lo))
            if lo is not None else _logit(self.prior))
        if _count(self.bars_judged) is None:
            self.bars_judged = 0
        # Copies, never aliases: mutating the caller's list
        # or mover/history dicts must not rewrite the state.
        self.last_evidence = (
            [_sound_evidence(e)
             for e in self.last_evidence[:_MAX_EVIDENCE]
             if isinstance(e, Evidence)]
            if isinstance(self.last_evidence, (list, tuple))
            else [])
        self.last_movers = _sound_movers(self.last_movers)
        self.history = (
            [dict(h) for h in self.history[-200:]
             if isinstance(h, dict)]
            if isinstance(self.history, (list, tuple)) else [])

    def _log_odds(self) -> float:
        """Current log-odds, revalidated: forged/persisted
        extremes are capped so a breach can always collapse
        the state, and a corrupt value falls back to the
        (sanitized) prior, never to a parsed string."""
        fields = self.__dict__ if isinstance(
            self.__dict__, dict) else {}
        lo = _fin(fields.get("log_odds"))
        return (max(-LOG_ODDS_MAX, min(LOG_ODDS_MAX, lo))
                if lo is not None
                else _logit(_prior(fields.get("prior"))))

    @property
    def conviction(self) -> float:
        return _sigmoid(self._log_odds())

    @property
    def alive(self) -> bool:
        return self.conviction >= KILL_CONVICTION

    @classmethod
    def from_score(cls, score: float | None) -> ValidityState:
        """Prior from a 0-100 decision score; unmeasured setups
        start at a plain 0.6 — placed, therefore believed, but
        not strongly."""
        s = _fin(score)
        # Out of the 0-100 contract is corrupt, not strong:
        # a huge score fabricated the maximum prior.
        if s is None or not 0.0 < s <= 100.0:
            return cls()
        return cls(prior=min(0.9, max(0.4, s / 100.0)))

    def to_dict(self) -> dict:
        # Stored fields via unbound reads: a subclass
        # conviction/alive property must not journal a keep,
        # and forged movers never persist as NaN/objects.
        fields = self.__dict__ if isinstance(
            self.__dict__, dict) else {}
        lo = ValidityState._log_odds(self)
        conv = _sigmoid(lo)
        return {
            "prior": round(_prior(fields.get("prior")), 4),
            "conviction": round(conv, 4),
            "log_odds": round(lo, 4),
            "bars_judged": _count(fields.get("bars_judged")) or 0,
            "alive": conv >= KILL_CONVICTION,
            "movers": _sound_movers(fields.get("last_movers")),
        }


def _sound_movers(movers) -> list:
    """Movers as bounded, finite, copied dicts: forged
    aggregates (NaN contribution, object detail, surrogate
    text) never journal or persist, and the copies break
    aliasing with the caller's dicts."""
    out = []
    if not isinstance(movers, (list, tuple)):
        return out
    for m in islice(movers, _MAX_EVIDENCE):
        if type(m) is not dict:
            continue
        contrib = _fin(m.get("contribution"))
        value = _fin(m.get("value"))
        if contrib is None or value is None:
            continue
        weight = _fin(m.get("weight"))
        out.append({
            "name": _canonical_name(m.get("name")),
            "value": max(-1.0, min(1.0, value)),
            "weight": (max(0.0, min(4.0, weight))
                       if weight is not None else 0.0),
            "contribution": max(-44.0, min(44.0, contrib)),
            "detail": _detail(m.get("detail"))})
    return out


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
        self.movers = _sound_movers(self.movers)
        self.evidence = (
            [_sound_evidence(e)
             for e in islice(self.evidence, _MAX_EVIDENCE)
             if isinstance(e, Evidence)]
            if isinstance(self.evidence, (list, tuple)) else [])
        self.detail = _detail(self.detail) \
            if type(self.detail) is str else ""

    def _conviction(self) -> float:
        fields = self.__dict__ if isinstance(
            self.__dict__, dict) else {}
        conv = _fin(fields.get("conviction"))
        return max(0.0, min(1.0, conv)) if conv is not None \
            else 0.0

    def _sound_movers(self) -> list:
        fields = self.__dict__ if isinstance(
            self.__dict__, dict) else {}
        return _sound_movers(fields.get("movers"))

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
                f"{self._conviction():.2f} (< {KILL_CONVICTION}): "
                f"{bits or 'no single mover — sustained drift'}")

    def keep_detail(self) -> str:
        pos = [m for m in self._sound_movers()
               if m["contribution"] > 0]
        pos.sort(key=lambda m: -m["contribution"])
        bits = "; ".join(
            f"{m['name']} {m['value']:+.2f}"
            for m in pos[:3])
        return (f"conviction {self._conviction():.2f} holds"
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
    for item in _evidence_items(evidence):
        if isinstance(item, Evidence):
            # Revalidate at the boundary: a forged reading
            # (NaN value, inf force, variant-spelled age)
            # argues as the neutral/canonical reading it
            # sanitizes to, never as forged.
            ev = _sound_evidence(item)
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
                 # Strongest force wins; an equal-and-opposite
                 # tie fails closed (the kill fact is not
                 # outvoted by list order).
                 max(evs, key=lambda e: (
                     abs(e.force), -e.force)).force)
        for name, evs in by_name.items()]
    total_w = 0.0
    weighted = 0.0
    force = 0.0
    movers = []
    for ev in evidence:
        # Unbound: a subclass weight() returning 0 for kill
        # evidence must not suppress erosion.
        w = EvidenceWeights.weight(weights, ev.name)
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
    fields = state.__dict__ if isinstance(
        state.__dict__, dict) else {}
    pre_lo = ValidityState._log_odds(state)
    new_lo = max(-LOG_ODDS_MAX, min(LOG_ODDS_MAX, (
        DECAY * pre_lo + GAIN * accum + force)))
    if _sigmoid(pre_lo) < KILL_CONVICTION:
        # Dead is terminal for the state: neutral decay
        # toward 0.5 (or a supportive bar after the caller
        # crashed before its terminal transition) must never
        # resurrect a collapsed setup.  Further erosion is
        # still journaled; recovery above the floor is not.
        new_lo = min(new_lo, pre_lo)
    object.__setattr__(state, "prior", _prior(fields.get("prior")))
    object.__setattr__(state, "log_odds", new_lo)
    object.__setattr__(
        state, "bars_judged",
        min(10 ** 9, (_count(fields.get("bars_judged")) or 0) + 1))
    object.__setattr__(state, "last_evidence", list(evidence))
    movers.sort(key=lambda m: -abs(m["contribution"]))
    # Copies: mutating the verdict's movers must not rewrite
    # the state's journaled movers (and vice versa).
    object.__setattr__(
        state, "last_movers", [dict(m) for m in movers])
    conv = _sigmoid(new_lo)
    verdict = Verdict(
        conviction=conv, alive=conv >= KILL_CONVICTION,
        movers=movers, evidence=list(evidence), detail="")
    verdict.detail = (verdict.keep_detail() if verdict.alive
                      else verdict.kill_detail())
    history = fields.get("history")
    if type(history) is not list:
        # A list subclass that raises on append (or junk)
        # cannot crash the judgment after conviction moved.
        try:
            history = [dict(h) for h in islice(
                history, 200) if isinstance(h, dict)] \
                if isinstance(history, (list, tuple)) else []
        except Exception:  # noqa: BLE001 — unreadable history
            history = []
    elif len(history) > 199:
        history = [dict(h) if isinstance(h, dict) else h
                   for h in history[-199:]]
    object.__setattr__(state, "history", history)
    history.append({
        "bars_judged": state.__dict__["bars_judged"],
        "conviction": round(conv, 4),
        "alive": verdict.alive,
        "top_mover": movers[0]["name"] if movers else None})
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
    try:
        duplicate = any(fn is known for known in _PRODUCERS)
    except Exception:  # noqa: BLE001 — forged registry
        duplicate = True
    if callable(fn) and not duplicate:
        _PRODUCERS.append(fn)
    return fn


def _ctx_snapshot(ctx: dict) -> dict:
    """Per-producer context copy: nested frames are copied
    too, so a producer cannot rewrite the bars/direction a
    later producer reads."""
    snap = dict(ctx)
    frames = snap.get("frames")
    if isinstance(frames, dict):
        copied = {}
        for tf, frame in islice(frames.items(), 32):
            if isinstance(frame, dict):
                copied[tf] = {
                    k: (list(v) if isinstance(v, list) else v)
                    for k, v in islice(frame.items(), 16)}
            else:
                copied[tf] = frame
        snap["frames"] = copied
    return snap


def producers() -> list:
    return list(_PRODUCERS)


def gather_evidence(ctx: dict) -> list:
    """Every registered producer reads the current context.
    A producer that crashes abstains — a failed read is not
    evidence against the setup."""
    if not isinstance(ctx, dict):
        return []
    # Snapshot: a producer mutating ctx must not rewrite the
    # context later producers (or the caller) read — a vandal
    # producer flipped direction/price for the breach read.
    try:
        ctx = dict(ctx)
    except Exception:  # noqa: BLE001 — unreadable ctx abstains
        return []
    out: list = []
    try:
        registry = tuple(_PRODUCERS)
    except Exception:  # noqa: BLE001 — forged registry
        registry = ()
    for fn in registry:
        try:
            ev = fn(_ctx_snapshot(ctx))
        except Exception:  # noqa: BLE001 — producer abstains;
            # a crashed read is not evidence against the setup
            ev = None
        if isinstance(ev, Evidence):
            out.append(_sound_evidence(ev))
    extra = ctx.get("extra")
    out.extend(_sound_evidence(e)
               for e in _evidence_items(extra)
               if isinstance(e, Evidence))
    return out


def _arr(frame: dict, key: str):
    """Sound price array or absent: one corrupt bar (NaN/inf/
    negative/bool/string) voids the read — an inf close read
    as full bias support, a NaN high as neutral structure.
    Consumption is bounded and a stream that dies or runs
    past the cap is absent, never a stale truncated series
    read as current bars."""
    v = frame.get(key) if isinstance(frame, dict) else None
    if v is None or isinstance(
            v, (str, bytes, dict, set, frozenset)):
        return None
    try:
        raw = list(islice(iter(v), _MAX_BARS + 1))
    except Exception:  # noqa: BLE001 — broken stream = absent
        return None
    if not raw or len(raw) > _MAX_BARS:
        return None
    vals = []
    for x in raw:
        # Fast path for the live shape (plain floats);
        # anything else takes the full _pos validation.
        if type(x) is float:
            if not 0.0 < x <= 1e15:
                return None
            vals.append(x)
        elif type(x) is int:
            if not 0 < x <= 10 ** 15:
                return None
            vals.append(float(x))
        else:
            v = _pos(x)
            if v is None:
                return None
            vals.append(v)
    return vals


def _frame_arrays(frame):
    """Validated OHLC arrays for one frame, or None.

    Present fields must be sound, one length, and describe
    bars that can exist: low <= open/close <= high.  An
    impossible bar (close above its high, high below its
    low) is a corrupt feed splice — every producer reading
    that frame abstains rather than grading fiction.  A
    frame carrying only some fields validates those fields
    against each other.  ``{}`` = no frame supplied."""
    if frame is None:
        return {}
    if not isinstance(frame, dict):
        return None
    arrays = {}
    for key in ("open", "high", "low", "close"):
        if frame.get(key) is None:
            continue
        arr = _arr(frame, key)
        if arr is None:
            return None
        arrays[key] = arr
    if not arrays:
        return {}
    if len({len(a) for a in arrays.values()}) != 1:
        return None
    highs, lows = arrays.get("high"), arrays.get("low")
    for i in range(len(next(iter(arrays.values())))):
        lo = lows[i] if lows else None
        hi = highs[i] if highs else None
        if lo is not None and hi is not None and lo > hi:
            return None
        for key in ("open", "close"):
            v = arrays[key][i] if key in arrays else None
            if v is not None and ((lo is not None and v < lo)
                                  or (hi is not None
                                      and v > hi)):
                return None
    return arrays


def _frames(ctx: dict) -> dict:
    f = ctx.get("frames")
    return f if isinstance(f, dict) else {}


def _entry_tf(ctx: dict) -> str:
    tf = ctx.get("entry_tf")
    if type(tf) is str and tf.strip():
        return tf.strip().upper()
    return "H1"


def _entry_arrays(ctx: dict, *, fallback: bool):
    """Entry-clock frame arrays: ``{}`` absent, ``None``
    present-but-impossible (abstain, never silently read a
    different clock instead)."""
    frames = _frames(ctx)
    frame = frames.get(_entry_tf(ctx))
    if not frame and fallback:
        frame = frames.get("H1")
    return _frame_arrays(frame)


def _kind(ctx: dict):
    """Pending kind, canonical: absent reads as limit (the
    resting-order default); a present kind that is not
    limit/stop abstains the displacement read instead of
    silently grading it as a limit (the sign flips)."""
    if "kind" not in ctx:
        return "limit"
    kind = ctx.get("kind")
    if kind is None or kind == "":
        return "limit"
    if type(kind) is not str:
        return None
    kind = kind.strip().lower()
    return kind if kind in ("limit", "stop") else None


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
    atr = _atr(ctx)
    if d is None or atr is None:
        return None
    # HTF only: entry-TF bias deteriorates precisely as price
    # pulls back into a resting limit — that deterioration is
    # the fill mechanism, not the thesis dying.  The thesis
    # lives on D1/H4.
    reads = []
    for tf, w in (("D1", 1.0), ("H4", 0.8)):
        arrays = _frame_arrays(frames.get(tf))
        closes = arrays.get("close") if arrays else None
        if not closes or len(closes) < 30:
            continue
        e50 = _ema(closes, 50)
        e200 = _ema(closes, 200)
        if e50 is None or e200 is None:
            continue
        pos = max(-1.0, min(
            1.0, _scaled(closes[-1] - e200, atr) / 2.0))
        trend = max(-1.0, min(
            1.0, _scaled(e50 - e200, atr) / 2.0))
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
    if frames.get("H4"):
        tf, arrays = "H4", _frame_arrays(frames.get("H4"))
    else:
        tf = _entry_tf(ctx)
        arrays = _entry_arrays(ctx, fallback=False)
    highs = arrays.get("high") if arrays else None
    lows = arrays.get("low") if arrays else None
    if not highs or not lows or len(highs) < 40:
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
    high_prog = _scaled(hh[2] - hh[0], atr) / 2.0
    low_prog = _scaled(ll[2] - ll[0], atr) / 2.0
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
    tf = _entry_tf(ctx)
    # Own clock only: H1 bodies journaled as an M5 read are
    # wrong-clock evidence (owner: own trigger clock).
    arrays = _entry_arrays(ctx, fallback=False)
    o = arrays.get("open") if arrays else None
    c = arrays.get("close") if arrays else None
    if not o or not c or len(c) < 6:
        return None
    d = _dir(ctx.get("direction"))
    atr = _atr(ctx)
    kind = _kind(ctx)
    if d is None or atr is None or kind is None:
        return None
    bodies = [_scaled(c[i] - o[i], atr)
              for i in range(len(c) - 5, len(c))]
    # Signed displacement in the setup's direction, recent
    # bars weighted heavier; opposing displacement is negative.
    wsum = sum(1.0 + 0.5 * i for i in range(len(bodies)))
    disp = sum(b * (1.0 + 0.5 * i)
               for i, b in enumerate(bodies)) / wsum
    disp = max(-10.0, min(10.0, disp))
    if kind == "stop":
        val = max(-1.0, min(1.0, d * disp))
    else:
        # Toward the level = against direction for a limit.
        val = max(-1.0, min(1.0, -0.5 * d * disp))
    return Evidence(
        "opposing_displacement", val,
        f"last-5 {tf} bodies net {disp:+.2f} ATR "
        f"({kind} reading)")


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
    level = _pos(ctx.get("level"))
    if level is not None and (level - inv) * d <= 0:
        return None  # invalidation not on the loss side
    through = (inv - price) * d  # >0 = breached
    if through > 0:
        # A close through invalidation is a fact, not a
        # scale read: corrupt/absent ATR must not suppress
        # it (it did — the setup stayed alive through its
        # own invalidation whenever ATR was junk).
        return Evidence(
            "invalidation_breach", -1.0,
            f"close {price:.2f} through invalidation "
            f"{inv:.2f}",
            force=-4.0)
    # Not breached: the wick/intact reads are ATR-graded,
    # so absent/corrupt ATR abstains them.
    atr = _atr(ctx)
    if atr is None:
        return None
    if through <= 0:
        # Traded through intraday but closed back: the
        # invalidation was touched by the market — strong
        # evidence against, mitigated by the close-back.
        arrays = _entry_arrays(ctx, fallback=False)
        if arrays is None:
            return None  # impossible bars: no wick read
        lows = arrays.get("low")
        highs = arrays.get("high")
        extreme = (lows[-1] if d > 0 and lows else
                   highs[-1] if d < 0 and highs else None)
        if extreme is not None and \
                (inv - extreme) * d > 0:
            # Close Rule (owner 2026-10-15): a wick through
            # invalidation that closes back is a stop-hunt /
            # sweep reclaim, NOT a breach — only a CLOSE
            # beyond invalidates.  Graded mild evidence by
            # depth, never a force kill.
            depth = _scaled((inv - extreme) * d, atr)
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
        dist = _scaled(-through, atr)
        return Evidence(
            "invalidation_breach", 0.0,
            f"invalidation {inv:.2f} intact "
            f"({dist:.1f} ATR away)")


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
        depth = _scaled(through, atr)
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
    dist = _scaled(abs(price - level), atr)
    arrays = _entry_arrays(ctx, fallback=False)
    if arrays is None:
        return None  # impossible bars: no approach read
    closes = arrays.get("close")
    approach = 0.0
    if closes and len(closes) >= 6:
        # Movement toward the level over recent bars, in ATR.
        toward = _scaled(abs(closes[-6] - level)
                         - abs(closes[-1] - level), atr)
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
    move = max(-100.0, min(100.0, move))  # bounded scale read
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
    if cur is None:
        # Gone is a fact, not a scale read: a corrupt floor
        # must not suppress it.
        return Evidence(
            "rescore", -0.7,
            "playbook no longer emits this setup at this level")
    cur = _fin(cur)
    floor = _fin(ctx.get("score_floor", 0.0))
    # Scores live on the 0-100 contract: out-of-range cur
    # fabricated full support, an out-of-range floor full
    # opposition.  Either corrupt = abstain.
    if cur is None or not 0.0 <= cur <= 100.0 \
            or floor is None or not 0.0 <= floor <= 100.0:
        return None
    if floor > 0:
        val = max(-1.0, min(1.0, (cur - floor) / max(floor, 1.0)
                            * 2.0 + 0.3))
    elif cur > 0:
        val = 0.3
    else:
        # A zero re-score with no floor is no emission
        # strength, never +0.3 support.
        val = -0.7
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
    if type(ctx.get("entry_tf")) is not str \
            or not ctx["entry_tf"].strip():
        return None  # per-TF weights: no clock, no read
    tf = _entry_tf(ctx)
    arrays = _entry_arrays(ctx, fallback=False)
    if not arrays:
        return None
    o, h = arrays.get("open"), arrays.get("high")
    low, c = arrays.get("low"), arrays.get("close")
    if not o or not h or not low or not c or len(c) < 6:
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
