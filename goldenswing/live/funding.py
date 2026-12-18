"""Funding-event detectors (spec §3.3(c) / §4.2, mining A12).

The dissolved STATE 3-5 chain's evaluators — displacement,
confirmation, sweep — REUSED as detectors.  Under the rework they
no longer permit or forbid anything: each detected event carries
a colour (the score points the old chain already assigned:
CHoCH +10 / MSB +15 / inversion +5 in live/confirmation.py,
very-strong displacement +10 in live/displacement.py) and the
event's invalidation level.  The runner's funding ladder consumes
events to release layers and roll stops; the score floor, not the
event, authorized the position.

Also here: the absorption detector (A12) — failed pushes into the
zone that close back inside with a rejection wick.  Distinct from
a sweep: it needs no liquidity grab beyond the band, only proof
that sellers/buyers pushed and failed, repeatedly.

And the runaway read: confirmation's ``missed`` decision (price
ran > 1 ATR from the FVG) is exported as a flag — on the arrival
path it arms the PullbackWatch (spec §5) instead of resetting the
setup.  Nothing here deletes or bypasses the chain modules; they
are called, not gated on.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from ..finite import finite_or
from .confirmation import evaluate_confirmation
from .displacement import evaluate_displacement
from .sweep import classify_sweep

#: Colour table (spec §4.2).  Structure/displacement colours are
#: read off the verdicts' own score_adj (the chain's numbers);
#: these constants cover the events the chain never scored.
SWEEP_COLOUR = 5.0
WEAK_SWEEP_COLOUR = 2.0
FVG_COLOUR = 3.0
ABSORPTION_COLOUR = 4.0

# S7 SMT colour (P3): a live structural DXY divergence at a level
# funds REVERSAL entries (the transmission failure IS the fade's
# evidence).  Trend contexts consume SMT through the score's
# Macro block instead — no double-counting here.
SMT_COLOUR = 5.0
SMT_PLAYBOOKS = frozenset({
    "v_reversal", "turtle_soup", "retracement_trap", "judas_swing",
    "qm_m5", "qm_d1"})


_SECRET_RE = re.compile(
    r"(?i)\b(?:sk[-_][A-Za-z0-9_-]{6,}|ghp_[A-Za-z0-9]{6,}"
    r"|AKIA[A-Z0-9]{6,}|bearer\s+[A-Za-z0-9._-]{6,})")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b.")
#: Colour ceiling: the table's largest honest colour is the
#: MSB +15; a forged 1e9 colour minted score on base (intel9a).
MAX_COLOUR = 25.0


def _clean_text(value, cap: int = 200) -> str:
    """Kind/detail/key text rendered downstream: plain,
    ANSI/control/markdown/secret payload stripped, capped."""
    if isinstance(value, bytes):
        text = value.decode("utf-8", "replace")
    elif isinstance(value, str):
        text = str.__str__(value)
    else:
        return ""
    text = _ANSI_RE.sub(" ", text)
    text = "".join(
        ch if unicodedata.category(ch) not in
        ("Cc", "Cf", "Zl", "Zp") else " " for ch in text)
    text = _SECRET_RE.sub("[redacted]", text)
    # Underscore stays: kind/key are programmatic identifiers
    # (smt_bullish, structure_shift, fvg_print) that consumers
    # match exactly — stripping it renamed every multi-word
    # kind ("smt bullish") and silently broke those matches.
    # Link/HTML injection needs the bracket/backtick chars,
    # which still go.
    text = re.sub(r"[\[\](){}<>`\\*~#|]", " ", text)
    return " ".join(text.split())[:cap].strip()


def _safe_direction(value) -> int:
    """Exactly +1/-1 from honest numeric dress, else 0.
    bool/1.9/NaN/string directions minted or raised on base."""
    if isinstance(value, (bool, str, bytes, bytearray)):
        return 0
    num = finite_or(value, 0.0)
    return int(num) if num in (1.0, -1.0) else 0


def _safe_positive(value) -> float | None:
    if isinstance(value, (bool, str, bytes, bytearray)):
        return None
    num = finite_or(value, -1.0)
    return num if num > 0 else None


def _safe_colour(value) -> float:
    if isinstance(value, (bool, str, bytes, bytearray)):
        return 0.0
    return min(max(finite_or(value, 0.0), 0.0), MAX_COLOUR)


def smt_funding_event(smt_event, *, playbook: str, direction: int,
                      at_level: bool) -> FundingEvent | None:
    """The S7 funding leg: an SMT event whose direction backs a
    REVERSAL playbook's trade AT A LEVEL becomes a funding event
    (colour +5) — the same evidentiary tier as a sweep print.
    Returns None when any leg of that sentence is missing."""
    # Type-dress legs (intel9a): at_level="false" is truthy,
    # direction=1.9 truncated to 1, NaN raised, a respelled
    # playbook ("V-Reversal") is the same honest playbook.
    if smt_event is None or at_level is not True:
        return None
    canon = re.sub(r"[\s\-]+", "_",
                   _clean_text(playbook, cap=64).lower())
    if canon not in SMT_PLAYBOOKS:
        return None
    want = _safe_direction(direction)
    got = _safe_direction(getattr(smt_event, "direction", 0))
    if want == 0 or got != want:
        return None
    return FundingEvent(
        kind=_clean_text(getattr(smt_event, "kind", "smt"),
                         cap=64) or "smt",
        colour=SMT_COLOUR,
        detail=_clean_text(
            getattr(smt_event, "detail", "SMT divergence"))
        or "SMT divergence")


@dataclass
class FundingEvent:
    kind: str               # structure_shift | displacement |
    # fvg_print | sweep | absorption
    colour: float           # score points this event is worth
    invalidation: float | None = None   # stop-roll target
    detail: str = ""
    key: str = ""           # stable dedupe key (kind:bar identity)

    def __post_init__(self) -> None:
        # Forged events sanitize (intel9a): NaN/inf/huge colour,
        # inf invalidation and ANSI/markdown kind/detail rode
        # into score and journals on base.
        self.kind = _clean_text(self.kind, cap=64) or "event"
        self.colour = _safe_colour(self.colour)
        self.invalidation = _safe_positive(self.invalidation)
        self.detail = _clean_text(self.detail)
        self.key = _clean_text(self.key, cap=128)

    def to_dict(self) -> dict:
        # Re-sanitize: post-init mutation is the same forgery.
        return {"kind": _clean_text(self.kind, cap=64) or "event",
                "colour": _safe_colour(self.colour),
                "invalidation": _safe_positive(self.invalidation),
                "detail": _clean_text(self.detail),
                "key": _clean_text(self.key, cap=128)}


@dataclass
class FundingReport:
    events: list = field(default_factory=list)   # [FundingEvent]
    runaway: bool = False       # confirmation said "missed"
    confirm_decision: str = ""
    logs: list = field(default_factory=list)

    def _deduped(self) -> list:
        """Events with duplicate non-empty keys counted once:
        one sample aliased as many minted 4x colour on base
        (intel9a).  Forged non-event entries are absent."""
        out, seen = [], set()
        events = self.events if isinstance(
            self.events, (list, tuple)) else []
        for event in list(events)[:200]:
            if not isinstance(event, FundingEvent):
                continue
            key = _clean_text(event.key, cap=128)
            if key and key in seen:
                continue
            seen.add(key)
            out.append(event)
        return out

    @property
    def colour(self) -> float:
        return sum(_safe_colour(e.colour)
                   for e in self._deduped())

    def to_dict(self) -> dict:
        return {"events": [e.to_dict() for e in self._deduped()],
                "colour_total": float(self.colour),
                "runaway": self.runaway is True,
                "confirm_decision": _clean_text(
                    self.confirm_decision, cap=64)}


def _absorption(frame, *, direction: int, atr: float,
                zone: dict) -> FundingEvent | None:
    """A12: >= 2 failed pushes into the zone over the recent bars,
    the latest closing back inside with a rejection wick."""
    direction = _safe_direction(direction)
    atr = _safe_positive(atr)
    if frame is None or direction == 0 or atr is None:
        return None
    try:
        if len(frame) < 3 or not isinstance(zone, dict):
            return None
        top = _safe_positive(dict.get(zone, "top"))
        bottom = _safe_positive(dict.get(zone, "bottom"))
    except Exception:  # noqa: BLE001 — degenerate, absent
        return None
    if top is None or bottom is None or top <= bottom:
        return None
    try:
        work = frame
        if work.index.has_duplicates:
            # One bar aliased as 8 pushes minted absorption
            # colour on base (intel9a).
            work = work[~work.index.duplicated(keep="last")]
        if not work.index.is_monotonic_increasing:
            work = work.sort_index()
        bars = work.tail(8)
        rows = [(row["high"], row["low"], row["close"],
                 row["open"]) for _, row in bars.iterrows()]
        last_index = bars.index[-1]
    except Exception:  # noqa: BLE001 — degenerate, absent
        return None
    pushes = 0
    last_reject = False
    for raw_h, raw_l, raw_c, raw_o in rows:
        h = _safe_positive(raw_h)
        low = _safe_positive(raw_l)
        c = _safe_positive(raw_c)
        o = _safe_positive(raw_o)
        if None in (h, low, c, o) or h < low:
            last_reject = False
            continue
        rng = max(h - low, 1e-9)
        if direction > 0:
            into = low < top and c >= bottom  # pushed in, held
            wick = (c - low) / rng            # lower rejection
        else:
            into = h > bottom and c <= top
            wick = (h - c) / rng              # upper rejection
        if into:
            pushes += 1
            last_reject = wick >= 0.4
        else:
            last_reject = False
    if pushes >= 2 and last_reject:
        inv = bottom - 0.1 * atr if direction > 0 \
            else top + 0.1 * atr
        return FundingEvent(
            kind="absorption", colour=ABSORPTION_COLOUR,
            invalidation=inv,
            detail=f"{pushes} failed pushes into the zone, "
                   "latest rejected on closes",
            key=f"absorption:{last_index}")
    return None


def detect_funding_events(frame, *, direction: int, atr: float,
                          zone: dict | None = None,
                          sweep: dict | None = None,
                          disp_min_atr: float = 1.5,
                          volume_spike_min: float = 1.5
                          ) -> FundingReport:
    """Run every detector over the entry frame once.  Pure: the
    caller owns dedupe (event keys) and the ladder.

    ``frame`` is the style's entry frame (the narrative chain's
    convention: M15 bars, ATR of the HTF clock — the caller passes
    the ATR it already trades on).  ``zone`` is the armed zone dict
    (zones.to_dict shape) when the decision is at a zone.
    """
    report = FundingReport()
    # Degenerate legs (intel9a): NaN atr passed `atr <= 0` as
    # False and minted absorption with NaN invalidation; a
    # string atr raised; direction 0/NaN/bool fell into the
    # short branch.  All read absent, named in the log.
    direction = _safe_direction(direction)
    atr = _safe_positive(atr)
    try:
        frame_len = len(frame) if frame is not None else 0
    except Exception:  # noqa: BLE001 — lying frame, absent
        frame_len = 0
    if frame is None or frame_len < 3 or atr is None \
            or direction == 0:
        report.logs.append("funding: no frame/atr — no events")
        return report
    disp_min_atr = _safe_positive(disp_min_atr) or 1.5
    volume_spike_min = _safe_positive(volume_spike_min) or 1.5
    if zone is not None:
        zone_top = _safe_positive(
            dict.get(zone, "top")) if isinstance(zone, dict) \
            else None
        zone_bottom = _safe_positive(
            dict.get(zone, "bottom")) if isinstance(zone, dict) \
            else None
        if zone_top is None or zone_bottom is None \
                or zone_top <= zone_bottom:
            report.logs.append("funding: incoherent zone ignored")
            zone = None
    if sweep is not None:
        sweep_ok = isinstance(sweep, dict) and \
            _safe_positive(dict.get(sweep, "wick")) is not None
        if not sweep_ok:
            report.logs.append("funding: incoherent sweep ignored")
            sweep = None
    # --- sweep (also feeds displacement's required input)
    sweep_dict = sweep
    if zone is not None:
        try:
            sv = classify_sweep(frame, zone, direction=direction,
                                atr=atr)
        except Exception as exc:
            sv = None
            report.logs.append(f"funding: sweep detector failed: {exc}")
        if sv is not None:
            if sv.kind == "valid_sweep":
                report.events.append(FundingEvent(
                    kind="sweep", colour=SWEEP_COLOUR,
                    invalidation=float(sv.wick),
                    detail=sv.log or "sweep confirmed at the zone",
                    key=f"sweep:{sv.bar_ts}"))
                sweep_dict = {"bar_pos": sv.bar_pos, "wick": sv.wick}
            elif sv.kind == "weak_sweep":
                report.events.append(FundingEvent(
                    kind="sweep", colour=WEAK_SWEEP_COLOUR,
                    invalidation=float(sv.wick),
                    detail=sv.log or "weak sweep at the zone",
                    key=f"sweep:{sv.bar_ts}"))
                sweep_dict = {"bar_pos": sv.bar_pos, "wick": sv.wick}
    # --- displacement (+ its FVG) and confirmation colour
    disp = None
    if sweep_dict is not None:
        try:
            disp = evaluate_displacement(
                frame, sweep=sweep_dict, direction=direction,
                atr=atr, disp_min_atr=disp_min_atr,
                volume_spike_min=volume_spike_min)
        except Exception as exc:
            report.logs.append(
                f"funding: displacement detector failed: {exc}")
    if disp is not None:
        if disp.valid:
            report.events.append(FundingEvent(
                kind="displacement",
                colour=float(disp.score_adj) or 5.0,
                invalidation=(float(disp.extreme)
                              if disp.extreme else None),
                detail=disp.log or f"displacement {disp.strength}",
                key=f"displacement:{disp.leg_end_pos}"))
        if disp.fvg:
            report.events.append(FundingEvent(
                kind="fvg_print", colour=FVG_COLOUR,
                invalidation=(float(disp.fvg["bottom"])
                              if direction > 0 else
                              float(disp.fvg["top"])),
                detail="FVG printed by the displacement leg",
                key=f"fvg:{disp.fvg.get('bar_pos')}"))
        try:
            conf = evaluate_confirmation(
                frame, displacement={"fvg": disp.fvg},
                direction=direction, atr=atr)
        except Exception as exc:
            conf = None
            report.logs.append(
                f"funding: confirmation detector failed: {exc}")
        if conf is not None:
            report.confirm_decision = conf.decision
            if conf.decision == "missed":
                report.runaway = True
            if conf.decision == "confirm" and conf.score_adj:
                kind = conf.kind or "structure"
                report.events.append(FundingEvent(
                    kind="structure_shift",
                    colour=float(conf.score_adj),
                    invalidation=(float(conf.choch_extreme)
                                  if conf.choch_extreme else None),
                    detail=conf.log or f"{kind} confirmed",
                    key=f"structure:{conf.break_pos}"))
    # --- absorption at the zone (A12; independent of any sweep)
    if zone is not None:
        try:
            ab = _absorption(frame, direction=direction, atr=atr,
                             zone=zone)
        except Exception as exc:
            ab = None
            report.logs.append(
                f"funding: absorption detector failed: {exc}")
        if ab is not None:
            report.events.append(ab)
    return report
