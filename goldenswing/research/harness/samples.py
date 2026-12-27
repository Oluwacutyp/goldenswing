"""Research samples + execution-friction assumptions.

Ported shape: NexusTradingForexBot (Opselon, MIT)
``src/nexus_scalp/research/models.py`` — ``ExecutionAssumptions``,
``ZeroFrictionError`` / ``ensure_not_zero_friction`` (their E1 guard),
and the ``ResearchSample`` decision/outcome timestamp pair.  Rewritten
in GS idiom (frozen dataclasses, pandas-era plain floats; no pydantic).

GS differences, deliberate:
- Friction is denominated in USD per ounce (the MT5 export's spread
  column, median 240 points = $0.24/oz on XAUUSDm, which is quoted
  to 3 decimals so 1 point = $0.001 — corroborated by the export's
  tick file, ask-bid median $0.20), not Nexus ticks.
- A sample carries ``r_gross`` and ``risk_usd`` separately so friction
  is charged per trade in units of THAT trade's risk
  (``net = gross - friction_usd / risk_usd``) — the convention the
  levels_qm measurement used.  A sample whose risk is unknown cannot
  be friction-charged and is refused, never silently zero-costed.
"""
from __future__ import annotations

import math
import numbers
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

#: The literal "<redacted>" placeholder a redactor emits in place
#: of a secret value is not itself a secret (a placeholder glued
#: to a real value still flags) — otherwise every cleaned sample
#: is refused by its own validator and silently skipped.
#: Secret-shaped text in an identity/provenance field: these
#: strings are printed in verdict summaries and error messages,
#: so a credential pasted into one leaks with the measurement
#: (back9c).  Shape only — a playbook named "tokenomics" is a
#: name, "token: <value>" is a credential.  The redaction
#: markers themselves ("token=<redacted>", "Bearer [redacted]")
#: are not credentials: the mt5-export redactor emits exactly
#: that shape, and flagging it made TradeSample reject its own
#: redacted exit_reason, silently dropping the sample.  A
#: marker glued to more value characters still flags.
_REDACTED_MARKER = r"(?!(?:<redacted>|\[redacted\])(?![A-Za-z0-9_.\-]))"
_SECRET_SHAPE_RE = re.compile(
    r"(?i)(?:api[._\- ]?key|private[._\- ]?key|access[._\- ]?key|"
    r"pass[._\- ]?word|passphrase|access[._\- ]?token|"
    r"auth[._\- ]?token|token|secret|password|passwd|pwd|"
    r"authorization|bearer|credential)\s*[:=]\s*"
    + _REDACTED_MARKER + r"\S+"
    r"|\bbearer\s+" + _REDACTED_MARKER + r"\S+"
    r"|\b(?:sk-|gh[pousr]_)[A-Za-z0-9_-]{8,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{8,}"
    r"|\bAKIA[0-9A-Z]{12,}"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "і": "i", "ј": "j", "ѕ": "s", "һ": "h",
    "ο": "o", "α": "a", "ε": "e", "ρ": "p", "τ": "t", "ν": "v",
    "κ": "k", "χ": "x"})


def secret_shaped(value: str) -> bool:
    return bool(_SECRET_SHAPE_RE.search(value))


def _clean_text(value, limit: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) \
        and len(value) <= limit \
        and all(ch.isprintable() and ch not in "\u2028\u2029"
                 for ch in value) \
        and not secret_shaped(value)


def canon_identity(value: str) -> str:
    """Respelled-identity key: fullwidth/homoglyph/zero-width/
    combining/case variants of one id are one observation."""
    s = unicodedata.normalize("NFKC", value)
    s = "".join(ch for ch in s
                if unicodedata.category(ch)
                not in ("Cf", "Mn", "Me"))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return " ".join(s.translate(_HOMOGLYPHS).split()).casefold()


def finite_number(value) -> float | None:
    """Finite exact number or None.  Str/bool are corrupt
    reads, never coerced; numpy scalars are numbers.Real."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return None
    return out if math.isfinite(out) else None


def exact_int(value) -> int | None:
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Integral):
        return None
    return int(value)


def valid_datetime(value) -> bool:
    """A real datetime (pd.Timestamp qualifies; pd.NaT and
    timestamp strings do not — string timestamps sorted
    lexically and leaked across splits)."""
    if not isinstance(value, datetime):
        return False
    try:
        # A tzinfo that cannot produce an offset is corrupt.
        return value.tzinfo is None or value.utcoffset() is not None
    except Exception:  # noqa: BLE001
        return False


def _tz_aware(value: datetime) -> bool:
    try:
        return value.utcoffset() is not None
    except Exception:  # noqa: BLE001
        return False


#: XAUUSDm MT5 point size: quoted to 3 decimals, so 1 point =
#: $0.001/oz and the spread column's 240 points = $0.24/oz (tick
#: ask-bid median in the same export: $0.20).  A 0.01 point here
#: charges 10x the real friction.
XAUUSD_POINT_USD = 0.001
#: Median spread of the 2026-12-11 MT5 export (M15/H4/M5 all 240 pts
#: x $0.001 = $0.24/oz).
GS_EXPORT_MEDIAN_SPREAD_USD = 0.24


class ZeroFrictionError(ValueError):
    """A research run priced every fill at zero transaction cost."""


@dataclass(frozen=True)
class ExecutionAssumptions:
    """Friction charged to every sample, USD per ounce.

    ``spread_usd`` is the round-trip spread paid; ``slippage_usd`` is
    adverse slippage on top.  Both default to the GS export median
    shape ONLY via :meth:`gs_export` — the bare constructor defaults
    to zero so a caller who forgets friction trips the refusal
    instead of silently inheriting a number.
    """

    spread_usd: float = 0.0
    slippage_usd: float = 0.0
    provenance: str = "EXPLICIT"

    def __post_init__(self) -> None:
        validate_assumptions(self)

    @property
    def friction_usd(self) -> float:
        validate_assumptions(self)
        total = float(self.spread_usd) + float(self.slippage_usd)
        if not math.isfinite(total):
            raise ValueError("friction_usd is not finite")
        return total

    @classmethod
    def gs_export(cls, slippage_usd: float = 0.0) -> ExecutionAssumptions:
        """The measured export friction: median spread $0.24/oz."""
        return cls(
            spread_usd=GS_EXPORT_MEDIAN_SPREAD_USD,
            slippage_usd=slippage_usd,
            provenance="GS_MT5_EXPORT_20261211_MEDIAN_SPREAD",
        )

    def with_perturbation(self, spread: float = 0.0,
                          slippage: float = 0.0) -> ExecutionAssumptions:
        """A NEW bundle with added stress (Nexus robustness shape)."""
        validate_assumptions(self)
        add_spread, add_slip = finite_number(spread), \
            finite_number(slippage)
        if add_spread is None or add_slip is None:
            raise ValueError(
                f"perturbation must be finite numbers, got "
                f"spread={spread!r} slippage={slippage!r}")
        return ExecutionAssumptions(
            spread_usd=float(self.spread_usd) + add_spread,
            slippage_usd=float(self.slippage_usd) + add_slip,
            provenance=self.provenance + "+STRESS",
        )


def validate_assumptions(assumptions) -> None:
    """Exact-type check, re-run at use so a mutated/forged
    bundle (inf/bool/str friction) never prices a run."""
    # Exact type: a subclass can override friction_usd /
    # with_perturbation to lie about the friction it charges
    # while its fields read clean (bt6b).
    if type(assumptions) is not ExecutionAssumptions:
        raise ValueError(
            f"assumptions must be ExecutionAssumptions, got "
            f"{type(assumptions).__name__}")
    for name in ("spread_usd", "slippage_usd"):
        v = finite_number(getattr(assumptions, name, None))
        if v is None or not 0 <= v <= 1e7:
            raise ValueError(
                f"{name} must be finite and >= 0, got "
                f"{getattr(assumptions, name, None)!r}")
    if not _clean_text(assumptions.provenance, 200):
        raise ValueError("provenance must be a non-empty string")


def ensure_not_zero_friction(assumptions: ExecutionAssumptions, *,
                             allow: bool = False, context: str = "") -> None:
    """Refuse a zero-friction run unless explicitly allowed (E1 guard).

    Zero friction = spread AND slippage both zero.  ``allow=True`` is
    the explicit opt-out for analytical frictionless comparisons; it
    is never the default anywhere in this package.
    """
    validate_assumptions(assumptions)
    if not isinstance(allow, bool):
        raise ValueError(f"allow must be a bool, got {allow!r}")  # noqa: TRY004 - domain validation
    if not allow and assumptions.friction_usd == 0.0:
        raise ZeroFrictionError(
            "ZERO-FRICTION run refused: spread_usd=0 and slippage_usd=0 "
            "would silently overstate performance. Pass real friction "
            "(e.g. ExecutionAssumptions.gs_export()) or allow=True for "
            "explicit frictionless analytics."
            + (f" Context: {context}" if context else ""))


@dataclass(frozen=True)
class TradeSample:
    """One closed, pre-simulated trade as a research observation.

    ``decision_ts`` is when the setup was knowable (touch/signal bar);
    ``outcome_ts`` is when its result became known (exit bar).  The
    purge machinery keys off the pair: a sample whose outcome horizon
    crosses a fold boundary leaks and is purged from train.
    ``r_gross`` is R before friction (the candidate adapter
    restores it from the simulator's net outcome — storing
    net here double-charged every harness sample);
    ``risk_usd`` is |entry - stop| in USD/oz for friction charging.
    """

    sample_id: str
    playbook: str
    direction: int                 # +1 long | -1 short
    decision_ts: datetime
    outcome_ts: datetime
    r_gross: float
    risk_usd: float
    entry_index: int = -1
    exit_index: int = -1
    exit_reason: str = ""
    spread_usd: float | None = None   # per-trade spread if measured

    def __post_init__(self) -> None:
        validate_trade_sample(self)

    def friction_usd(self, assumptions: ExecutionAssumptions) -> float:
        """Per-trade measured spread wins over the bundle spread;
        slippage from the bundle always applies."""
        validate_trade_sample(self)
        validate_assumptions(assumptions)
        spread = float(self.spread_usd) if self.spread_usd is not None \
            else float(assumptions.spread_usd)
        total = spread + float(assumptions.slippage_usd)
        if not math.isfinite(total) or total < 0:
            raise ValueError(
                f"sample {self.sample_id}: friction not finite/>=0")
        return total

    def r_net(self, assumptions: ExecutionAssumptions) -> float:
        net = float(self.r_gross) \
            - self.friction_usd(assumptions) / float(self.risk_usd)
        if not math.isfinite(net):
            raise ValueError(
                f"sample {self.sample_id}: r_net is not finite")
        return net


def validate_trade_sample(sample) -> None:
    """Exact-type validation, re-run at use (frozen dataclasses
    can still be mutated via object.__setattr__).  A negative/
    NaN/inf per-trade spread fabricated r_net; direction
    True/1.0 and NaT/string timestamps are corrupt reads."""
    # Exact type: a subclass can override r_net/friction_usd
    # to report a net the fields never earned (bt6b).
    if type(sample) is not TradeSample:
        raise ValueError(
            f"expected TradeSample, got {type(sample).__name__}")
    if not _clean_text(sample.sample_id, 500):
        raise ValueError("sample_id must be a clean string")
    if not _clean_text(sample.playbook, 200):
        raise ValueError(
            f"sample {sample.sample_id}: playbook must be a string")
    direction = exact_int(sample.direction)
    if direction not in (1, -1):
        raise ValueError(
            f"sample {sample.sample_id}: direction must be exact "
            f"+1/-1, got {sample.direction!r}")
    for name in ("decision_ts", "outcome_ts"):
        if not valid_datetime(getattr(sample, name)):
            raise ValueError(
                f"sample {sample.sample_id}: {name} must be a real "
                f"datetime, got {getattr(sample, name)!r}")
    if _tz_aware(sample.decision_ts) != _tz_aware(sample.outcome_ts):
        raise ValueError(
            f"sample {sample.sample_id}: decision/outcome tz mismatch")
    if sample.outcome_ts < sample.decision_ts:
        raise ValueError(
            f"sample {sample.sample_id}: outcome before decision "
            f"({sample.outcome_ts} < {sample.decision_ts})")
    # 1970/9999 clocks are epoch/fabrication artifacts, never a
    # measured decision (the bar loaders' clock band).
    if not 1980 <= sample.decision_ts.year <= 2100 \
            or not 1980 <= sample.outcome_ts.year <= 2100:
        raise ValueError(
            f"sample {sample.sample_id}: timestamps out of band")
    # A future decision/outcome is not measured history: a
    # 2099 population passed the OOS gate and walk-forward
    # outright (back9c).  One day of clock slack, the bar
    # loaders' convention; naive stamps read as UTC.
    horizon = datetime.now(timezone.utc) + timedelta(days=1)
    for stamp in (sample.decision_ts, sample.outcome_ts):
        aware = stamp if _tz_aware(stamp) \
            else stamp.replace(tzinfo=timezone.utc)
        if aware > horizon:
            raise ValueError(
                f"sample {sample.sample_id}: timestamp "
                f"{stamp.isoformat()} is in the future — "
                "not measured history")
    r_gross = finite_number(sample.r_gross)
    if r_gross is None or abs(r_gross) > 1e6:
        raise ValueError(
            f"sample {sample.sample_id}: r_gross not finite exact")
    risk = finite_number(sample.risk_usd)
    if risk is None or not 0 < risk <= 1e7:
        raise ValueError(
            f"sample {sample.sample_id}: risk_usd must be > 0 to "
            f"charge friction, got {sample.risk_usd!r}")
    if sample.spread_usd is not None:
        spread = finite_number(sample.spread_usd)
        if spread is None or not 0 <= spread <= 1e7:
            raise ValueError(
                f"sample {sample.sample_id}: spread_usd must be "
                f"finite and >= 0, got {sample.spread_usd!r}")
    entry, exit_ = exact_int(sample.entry_index), \
        exact_int(sample.exit_index)
    if entry is None or exit_ is None or entry < -1 or exit_ < -1:
        raise ValueError(
            f"sample {sample.sample_id}: entry/exit index corrupt")
    if entry >= 0 and exit_ >= 0 and exit_ < entry:
        raise ValueError(
            f"sample {sample.sample_id}: exit before entry")
    # Entry/exit are a pair: an exit with no entry (or the
    # reverse) is incoherent causal timing, and held bars
    # spanning zero time never happened (back9c).
    if (entry >= 0) != (exit_ >= 0):
        raise ValueError(
            f"sample {sample.sample_id}: entry/exit index pair "
            "is incoherent (one absent, one present)")
    if entry >= 0 and exit_ > entry \
            and sample.outcome_ts <= sample.decision_ts:
        raise ValueError(
            f"sample {sample.sample_id}: held bars span no time")
    if not isinstance(sample.exit_reason, str) \
            or len(sample.exit_reason) > 200 \
            or any(not ch.isprintable()
                   or ch in "\u2028\u2029"
                   for ch in sample.exit_reason) \
            or secret_shaped(sample.exit_reason):
        raise ValueError(
            f"sample {sample.sample_id}: exit_reason must be a string")


def validate_samples(samples) -> list:
    if not isinstance(samples, (list, tuple)):
        raise ValueError("samples must be a list of TradeSample")  # noqa: TRY004 - domain validation
    out = list(samples)
    for sample in out:
        validate_trade_sample(sample)
    # One observation, one row: a duplicated sample_id can land
    # the SAME trade in train and OOS (and double-counts in
    # metrics) — that is leakage, not a bigger population.
    ids = [sample.sample_id for sample in out]
    if len(set(ids)) != len(ids):
        raise ValueError(
            "duplicate sample_id in population — the same "
            "observation must not appear twice (train/OOS leak)")
    # A respelled id is the same duplicate (bt6b): "s19",
    # " S19 " and "s19 " are one observation wearing three
    # ids — exact-string dedupe let it double-count and
    # straddle a split.  (Identical fields under genuinely
    # distinct ids are distinct same-bar setups, bt4b.)
    normalized = [canon_identity(s.sample_id) for s in out]
    if len(set(normalized)) != len(normalized):
        raise ValueError(
            "duplicate sample_id in population under a "
            "respelled id — the same observation must not "
            "appear twice (train/OOS leak)")
    # Mixed naive/aware timestamps crash sorting with TypeError
    # and, worse, compare on different clocks if coerced.
    if out and len({_tz_aware(s.decision_ts) for s in out}) > 1:
        raise ValueError(
            "samples mix tz-naive and tz-aware decision_ts")
    return out
