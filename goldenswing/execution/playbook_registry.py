"""The ONE playbook registry for the MT5 engine (funnel patch §3).

Before this module, the playbook roster existed in two places that
had drifted apart: the runner's ``_get_playbooks()`` (17 names) and
``mt5_config.ALL_PLAYBOOK_NAMES`` (14).  The four range playbooks
were missing from the config list, which meant ``/set
playbook.range_qm off`` was rejected as "unknown playbook" and a
persisted kill-switch entry for one of them was silently dropped by
``mt5_config._clean`` — four live, executing playbooks could not be
killed from Telegram at all.

This registry is the single source of truth.  Everything else is
derived from it:

- the runner's H1-clocked roster (``_get_playbooks``),
- the native-clock routes (qm_m5 on M5 closes, qm_d1 on D1 closes),
- ``mt5_config``'s manageable name lists (``/set`` validation,
  ``_clean`` sanitisation, ``/config`` / ``/playbooks`` display).

Each entry declares the playbook's NATIVE clock and its route.  A
playbook is evaluated on its own clock or not at all: running one
timeframe's logic on another timeframe's bars mislabels the
patterns (the rule ``_get_playbooks``' docstring always stated for
qm_d1 — the registry makes it structural for every playbook).

Invariant (CI-pinned in tests/test_funnel_m5.py): roster routes
∪ native routes == the config-manageable set, exactly.
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass
from types import MappingProxyType

from ..contextmap import HuntingGround
from ..playbooks import (
    AbcdLooseBiasPlaybook,
    AbcdStrictM15Playbook,
    AdxHaHierPlaybook,
    AoHierM1Playbook,
    AroonHierM1Playbook,
    AuctionLVNTraversalPlaybook,
    AuctionRejectionHierPlaybook,
    AuctionValueAcceptancePlaybook,
    AuctionValueRejectionPlaybook,
    BbReversionCounterM1ClosePlaybook,
    BbReversionCounterM1Playbook,
    BbSqueezeHierM1Playbook,
    BearishEngulfingH1HierM1Playbook,
    BearishEngulfingM15HierM1Playbook,
    BearishHaramiM15HierM1Playbook,
    BprHierM1Playbook,
    BreakerMidpointH1Playbook,
    BreakerMidpointM15Playbook,
    BreakerSeqPlaybook,
    BullishEngulfingM15HaHierPlaybook,
    BumpRunDnM5Playbook,
    BumpRunDnM15Playbook,
    CciHierM1Playbook,
    CciHierM5BosPlaybook,
    CisdHaHierPlaybook,
    CloudHaHierPlaybook,
    CloudHierM1Playbook,
    DarkCloudM15HierM1Playbook,
    DiamondDnM15Playbook,
    DiamondDnPlaybook,
    DonchianHierM1Playbook,
    DoubleTopM15Playbook,
    DoubleTopPlaybook,
    EmaCrossHierM1Playbook,
    FibHierM1Playbook,
    FreshLevelH4Playbook,
    FVGEdgeM15Playbook,
    FVGLimitH4Playbook,
    FVGLimitPlaybook,
    FvgMidlineHierPlaybook,
    FVGMidlinePlaybook,
    HaBearishHaramiM15HierM1ClosePlaybook,
    HaBearishHaramiM15HierM1Playbook,
    HaBearishHaramiM15HierM5BosPlaybook,
    HaBearishHaramiM15HierRetestPlaybook,
    HaHangingManM15HierM1Playbook,
    HaInvertedHammerM15HaHierPlaybook,
    HangingManM15HierM1Playbook,
    HaThreeBlackCrowsH1HaHierPlaybook,
    HaThreeBlackCrowsM15HierM1Playbook,
    HaThreeWhiteSoldiersM15HaHierPlaybook,
    HaTweezerTopM15HierM1Playbook,
    HullHaHierPlaybook,
    IfvgHierM1Playbook,
    IfvgHierM5BosPlaybook,
    IfvgHierRetestPlaybook,
    InversionHierM1Playbook,
    InversionPlaybook,
    JudasSwingPlaybook,
    KeltnerHierM1ClosePlaybook,
    KeltnerHierM1Playbook,
    KijunBouncePlaybook,
    KillzoneHierPlaybook,
    KillzoneOpenPlaybook,
    LeftShoulderH4M1Playbook,
    LeftShoulderRetestCounterM1Playbook,
    LevelsH4SupBuyPlaybook,
    LevelsQMPlaybook,
    MacdHierM1Playbook,
    MacdHistHierM1Playbook,
    MarubozuBearishM15HierM1Playbook,
    MeanReversionExtensionFadePlaybook,
    MeanReversionFailedContinuationPlaybook,
    MMDisplacementPlaybook,
    NarrativePlaybook,
    ObMidpointH1Playbook,
    ObMidpointM15Playbook,
    ObvHaHierPlaybook,
    OrderBlockPlaybook,
    OwnerEmaDirPlaybook,
    OwnerShapeHaHierPlaybook,
    OwnerShapePlaybook,
    PennantM5Playbook,
    PivotHierM1Playbook,
    Playbook,
    PocHierM1Playbook,
    QMD1Playbook,
    QmM5HierM1Playbook,
    QmM5HierM5BosPlaybook,
    QmM5HierPlaybook,
    QmM5HierRetestPlaybook,
    QMM5Playbook,
    QmM15DailyHierPlaybook,
    QMM15DailyPlaybook,
    QmM15HierPlaybook,
    QMM15Playbook,
    RangeCompressionBreakoutPlaybook,
    RangeMeanReversionPlaybook,
    RangeQMPlaybook,
    RangeSweepReclaimPlaybook,
    RbsHaHierPlaybook,
    RectangleDnBiasPlaybook,
    RectangleDnH4Playbook,
    RetracementTrapPlaybook,
    RocHierM1Playbook,
    Rsi50HierM1Playbook,
    RsiCrossHierM1Playbook,
    RsiDivCounterM1Playbook,
    SarHierM1Playbook,
    SessionAsiaSweepPlaybook,
    SessionDriveReversalPlaybook,
    SessionOpeningBreakoutPlaybook,
    SessionOpeningFailurePlaybook,
    ShootingStarM15HierM1Playbook,
    StochHierM1Playbook,
    StochrsiHierM1Playbook,
    SupertrendHierM1Playbook,
    SweepReclaimAPlaybook,
    SweepReversalHaHierPlaybook,
    SweepReversalPlaybook,
    TrendBreakoutHoldPlaybook,
    TrendCombinedChochPlaybook,
    TrendEmaBounceTrailPlaybook,
    TrendImpulsePullbackPlaybook,
    TrendlineRetestPlaybook,
    TrendMomentumAccelerationPlaybook,
    TriangleBreakDnH1Playbook,
    TriangleBreakDnM5Playbook,
    TriangleBreakDnM15Playbook,
    TripleTopM5Playbook,
    TsiHierM1Playbook,
    TurtleSoupPlaybook,
    TweezerTopH1HierPlaybook,
    TweezerTopM15HierM1Playbook,
    TwoTouchSeqPlaybook,
    VolExpansionEscapePlaybook,
    VolFailedExpansionPlaybook,
    VReversalPlaybook,
    VwapHierM1Playbook,
    WilliamsHierM1Playbook,
)

#: Route: evaluated inside the H1-clocked signal path (the roster).
ROUTE_H1_ROSTER = "h1_roster"
#: Route: evaluated on its own native clock by a dedicated runner
#: path (``_run_qm_m5`` / ``_run_qm_d1``), never through the roster.
ROUTE_NATIVE = "native"
#: Route (Phase 2, owner §G ruling): the range family's SCHEDULED
#: evaluation contract — H4-close scenario generation + H1
#: refinement.  The route is LIVE (owner order 2026-11-25/27:
#: nothing shadowed, everything live directly): it journals
#: evaluations and analytical candidates, proposes scenarios to
#: the book, and its setups route to the order path on the
#: playbook's own trigger clock.  Range playbooks are members of
#: the trigger-path roster — that order authority is live.
ROUTE_RANGE_H4_H1 = "range_h4_h1"
#: Route (MarketSituation Pass 7a, SPEC §6.2): the volatility-
#: expansion family's SCHEDULED evaluation contract — scans on
#: each formation clock's close (H4 / H1 / M15), reading the
#: MarketSituation's multi-TF volatility state.  The route is
#: LIVE (owner order 2026-11-25/27: nothing shadowed,
#: everything live directly): it journals evaluations, arm
#: records and analytical candidates, proposes scenarios to the
#: book, and its setups route to the order path on the
#: playbook's own trigger clock.  These playbooks are members
#: of the trigger path on their own route.
ROUTE_VOLATILITY_EXPANSION = "volatility_expansion"
#: Route (MarketSituation Pass 7b, SPEC §6.1): the trend /
#: momentum family's SCHEDULED evaluation contract — scans
#: on each TRIGGER clock's close (H1 for H4-formed trends,
#: H4 for D1-formed), reading the MarketSituation's per-TF
#: states and relationship kinds.  The route is LIVE (owner
#: order 2026-11-25/27: nothing shadowed, everything live
#: directly): it journals evaluations, arm records and
#: analytical candidates, proposes scenarios to the book, and
#: its setups route to the order path on the playbook's own
#: trigger clock.  These playbooks are members of the trigger
#: path on their own route.
ROUTE_TREND_MOMENTUM = "trend_momentum"
#: Route (MarketSituation Pass 7c, SPEC §6.3): the auction /
#: value family's SCHEDULED evaluation contract — scans on
#: each TRIGGER clock's close (M15, for the H1-formed
#: developing value area), reading the developing value
#: state (live/developing_value.py — the §6.3 extension
#: the situation's location.value carries) on the H1
#: formation frame.  The route is LIVE (owner order
#: 2026-11-25/27: nothing shadowed, everything live
#: directly): it journals evaluations, arm records and
#: analytical candidates, proposes scenarios to the book,
#: and its setups route to the order path on the playbook's
#: own trigger clock (M15).  These playbooks are members of
#: the trigger path on their own route.
ROUTE_AUCTION_VALUE = "auction_value"
#: Route (MarketSituation Pass 7d, SPEC §6.4): the mean
#: reversion family's SCHEDULED evaluation contract —
#: scans on each TRIGGER clock's close (M15 and M5, for
#: the H1-formed extension episodes), reading the
#: developing value state (live/developing_value.py —
#: the §6.3 extension) and the trend core's momentum
#: read on the H1 formation frame.  The route is LIVE
#: (owner order 2026-11-25/27: nothing shadowed,
#: everything live directly): it journals evaluations,
#: arm records and analytical candidates, proposes
#: scenarios to the book, and its setups route to the
#: order path on the playbook's own trigger clock (M15
#: intraday / M5 scalp).  These playbooks are members of
#: the trigger path on their own route.
ROUTE_MEAN_REVERSION = "mean_reversion"
#: Route (MarketSituation Pass 7e, SPEC §6.5): the session /
#: opening range family's SCHEDULED evaluation contract —
#: scans on the TRIGGER clock's close (M15), reading the
#: day's session facts (the frozen Initial Balance, the
#: Asia range, prior-day value) on the H1 formation frame
#: via the engine's own session organs (live/day_context.py,
#: live/session_range.py).  The route is LIVE (owner order
#: 2026-11-25/27: nothing shadowed, everything live
#: directly): it journals evaluations, arm records and
#: analytical candidates, proposes scenarios to the book,
#: and its setups route to the order path on the playbook's
#: own trigger clock (M15).  These playbooks are members of
#: the trigger path on their own route.
ROUTE_SESSION_RANGE = "session_range"

#: Every route a spec may declare.  A spec on an undeclared route
#: falls out of every partition below — registered, manageable,
#: and never evaluated (dead-live by typo).  PlaybookSpec refuses
#: it at construction instead.
ROUTES: tuple[str, ...] = (
    ROUTE_H1_ROSTER, ROUTE_NATIVE, ROUTE_RANGE_H4_H1,
    ROUTE_VOLATILITY_EXPANSION, ROUTE_TREND_MOMENTUM,
    ROUTE_AUCTION_VALUE, ROUTE_MEAN_REVERSION,
    ROUTE_SESSION_RANGE)

#: Clocks a spec may declare (the nine-ladder plus W1/MN1).
KNOWN_TFS: tuple[str, ...] = (
    "M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4", "D1",
    "W1", "MN1")

#: Clock roles a spec's ``clocks`` overrides may name.
CLOCK_ROLES: tuple[str, ...] = (
    "context_tf", "formation_tf", "refinement_tf", "trigger_tf",
    "entry_tf", "management_tf", "invalidation_tf")

_NAME_RE = re.compile(r"[a-z][a-z0-9_]*")

#: Connected order routes outside the registry (below).  A spec
#: may never take one of these names: order_route_for /
#: management_horizon_for resolve the spec first, so a registry
#: entry named e.g. "hot_scalp" would silently shadow the
#: connected path while the census counted both as one.
RESERVED_PLAYBOOK_NAMES: frozenset = frozenset(
    {"hot_scalp", "arrival_zone"})


def _exact_name(name) -> str | None:
    """A playbook/policy name is an exact string or it is absent.

    Never ``str(name)``: an object whose ``__str__`` returns a
    registered name is not that playbook, and one whose
    ``__str__`` raises must not crash a lookup in the order path.
    """
    return name if isinstance(name, str) else None


@dataclass(frozen=True)
class PlaybookSpec:
    """One registered playbook: identity, class, native clock,
    route.  ``manageable`` is every registered playbook today (the
    kill switch is universal); the field exists so a future
    internal-only playbook must say so explicitly, in one place.

    ``native_tf`` is the playbook's GENERATION clock (the frame
    its patterns form on); ``refinement_tf`` is set only where a
    second clock refines entries (the range family: H4 generates,
    H1 refines).  ``trigger_tf`` is the playbook's OWN entry
    clock — the timeframe whose closes fire its trigger at a zone
    of that timeframe (owner order 2026-11-27: H1 is NOT the
    trigger; each playbook triggers on its own declared clock).
    None means the trigger clock is the generation clock
    (native_tf).  ``trigger_kind`` is derived from trigger_tf,
    never a hardcoded H1 default: ``<tf>_trigger_fire``."""
    name: str
    playbook_class: type
    native_tf: str
    route: str
    manageable: bool = True
    refinement_tf: str | None = None
    trigger_tf: str | None = None

    @property
    def trigger_kind(self) -> str:
        """The trigger event kind, derived from the playbook's own
        trigger clock — ``<tf>_trigger_fire``.  No H1 default: a
        playbook whose trigger clock is H1 says so by declaring
        it, not by falling back to it."""
        return f"{(self.trigger_tf or self.native_tf).lower()}_trigger_fire"

    #: Setup-lifecycle contract (owner rulings 2026-10-30 §1):
    #: how many native-clock bars a scan-detected candidate stays
    #: a live, routable setup, and which trigger routes it.  Every
    #: registered playbook's scheduled scan registers live,
    #: routable setups (owner order 2026-11-25/27: nothing
    #: shadowed, everything live directly); native routes keep
    #: their candidate_lifecycle windows.
    validity_bars: int = 6
    #: Step 15 (owner rulings 2026-10-30 §2): the playbook's declared
    #: ENTRY THESIS — "limit" (the setup enters when price returns to
    #: its level: pullback / mitigation / retracement / return-to-zone)
    #: or "market" (the setup's premise is the trigger firing itself:
    #: confirmed breakout / displacement continuation / immediate
    #: reaction — a resting limit contradicts the premise).  The order
    #: path journals the intent per candidate and enforces the family
    #: in select_order_type.  Default "limit": every roster playbook's
    #: own definition is a level-return premise except v_reversal,
    #: which declares "market" below (its definition enters on the
    #: reclaim bar's close).
    entry_thesis: str = "limit"
    #: QM chase adverse-selection skip (qmchase 2026-12-14):
    #: >0 = refuse admission when price already ran
    #: 0..chase_skip_atr xATR past entry_ref (the at-level
    #: wrong-side bucket whose resting limit fills on the
    #: immediate return). QM family declares 0.25; 0 disables.
    chase_skip_atr: float = 0.0
    #: Step 16 (owner rulings 2026-10-30 §3): the playbook's declared
    #: FLIP PREMISE — the premise, in the playbook's own words, that
    #: an asymmetry structure flip (a close through the last
    #: defended pivot on the score frame) invalidates.  Non-empty =
    #: a flip hard-refuses for this playbook, with the premise NAMED
    #: and the flip evidence journaled on the refusal.  Empty (the
    #: default, and every playbook today) = the flip is weighed
    #: evidence only: it zeroes the candidate's structure share and
    #: is recorded as the strongest opposing scenario, never a veto.
    #: Declaration discipline: declare ONLY where the playbook's own
    #: definition states the defended-structure close-through kills
    #: the setup.  Every registered playbook's premise invalidation
    #: is its own declared level (the signal's invalidation / the
    #: zone's far edge), already enforced by the setup lifecycle
    #: (Step 14) and the hard lines — the score flip is a
    #: floated-clock context read, not the playbook's own level, so
    #: no playbook declares one.
    flip_premise: str = ""
    #: Step 18 (owner rulings 2026-10-30 §4): the playbook's
    #: declared MANAGEMENT HORIZON — "scalp" | "intraday" |
    #: "swing" — determined by the setup's thesis, structural
    #: objective, intended holding period and target timeframe,
    #: NOT by its entry timeframe.  Grounding (the multi-TF
    #: hierarchy doctrine: Swing D1 / Intraday H4 / Scalp H1):
    #: the H1 roster and the H4 range family run H4-context
    #: theses with session/day objectives — intraday, hence the
    #: default; the native routes declare their own (qm_m5 is
    #: an M5-clock scalp system; qm_d1's QM objective is a
    #: multi-day D1 structure — swing).  The horizon selects
    #: the management POLICY at the resolution point
    #: (management_policy_for); policies are built only from
    #: established, tested rule sets — new horizon-specific
    #: parameters require chronological, cost-aware demo
    #: evaluation before they may resolve here (rulings §4).
    management_horizon: str = "intraday"
    #: The D1+H4 anchor (gs-core v0.3 port): True when this
    #: playbook trades INDEPENDENTLY of the anchor — the anchor
    #: still records its side on the judgment, but its action is
    #: "independent" and it never names itself in an abstain
    #: reason.  Default False for every playbook today: the
    #: anchor research (sweep & reclaim against H4 bias, -0.40 /
    #: -0.45 ATR in both halves) supports the anchor for all of
    #: them, including sweeps.  The owner declares independence
    #: per playbook later, by setting this flag — never by
    #: special-casing the judgment.
    anchor_independent: bool = False
    #: A REVERSAL playbook (owner case 2026-12-11): True when the
    #: playbook's own definition is a reversal at a zone/level —
    #: the trade is entered BECAUSE price turned there (FVG
    #: inversion retest, V capitulation reclaim, failed
    #: breakout / sweep then reclaim, false-break trap,
    #: Quasimodo, mean reversion to the value).  For such a
    #: playbook, disagreement with recent structure is the
    #: premise, not evidence against it — so the judgment's
    #: context reads against it (TF agreement / HTF bias) are
    #: evidence, never votes.  Default False: a continuation
    #: or pullback playbook's recent structure agrees with its
    #: trade, so structure disagreement still vetoes it.
    #: Declaration discipline: declare ONLY where the
    #: playbook's own definition states the turn at the level
    #: is the entry — never by name alone.
    reversal: bool = False
    #: MarketSituation Pass 2 (SPEC §4.4 / §8.4): the chart
    #: studies this family declares for its chart clocks —
    #: METADATA ONLY in this pass; the consumer is the chart
    #: program (Pass 10).  Empty = the family declares no
    #: studies of its own (the renderer's base set applies).
    chart_studies: tuple[str, ...] = ()
    #: MarketSituation Pass 2 (SPEC §4.4 / §6): optional CLOCK
    #: ROLE overrides for families whose roles differ from the
    #: route default — (role, timeframe) pairs over the roles
    #: formation_tf / refinement_tf / trigger_tf / entry_tf /
    #: management_tf.  The scenario book reads them when it
    #: builds a scenario's clocks; empty = the route default
    #: (native / refinement / trigger / trigger / management
    #: context) applies.  Metadata only: no detector reads this.
    clocks: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        """Refuse a degenerate spec loudly at construction.

        The registry is hand-edited per earner; every field here
        routes live evaluation, so a typo must fail at import,
        never as a silently dead / misrouted / unkillable
        playbook: an undeclared route falls out of every
        partition, a junk clock is never dispatched, a string
        ``"false"`` flag reads truthy, and a NaN validity window
        never expires.
        """
        if not isinstance(self.name, str) \
                or not _NAME_RE.fullmatch(self.name):
            raise ValueError(
                f"playbook name must be snake_case text: {self.name!r}")
        if self.name in RESERVED_PLAYBOOK_NAMES:
            raise ValueError(
                f"{self.name}: reserved connected-route name")
        cls = self.playbook_class
        if not isinstance(cls, type) \
                or not issubclass(cls, Playbook) \
                or getattr(cls, "__abstractmethods__", None):
            raise ValueError(
                f"{self.name}: playbook_class must be a concrete "
                f"Playbook subclass")
        # Identity must agree across the census: the registry
        # name is what config/kill-switch/journal route by, the
        # class name is what the instance stamps on candidates.
        # A mismatch registers one playbook and executes
        # another (unkillable by its registered name); a
        # non-True live flag ("false"/1) is a dead-live entry
        # the census counts as executing.
        try:
            cls_name, cls_live = cls.name, cls.live
        except Exception:  # noqa: BLE001 - junk class attrs refuse, never crash
            cls_name, cls_live = None, None
        if cls_name != self.name or cls_live is not True:
            raise ValueError(
                f"{self.name}: playbook_class declares "
                f"name={cls_name!r} live={cls_live!r}")
        # The class attrs the gates read are declarations too:
        # a bogus regime/session scope never fires (dead-live),
        # a NaN live_threshold never admits, a text "false"
        # flag reads truthy and gates the playbook forever.
        try:
            regime = cls.regime_scope
            session = cls.session_scope
            threshold = cls.live_threshold
            sweep_flag = cls.requires_sweep_confirmation
            narrative_flag = cls.requires_narrative_chain
            description = cls.description
            context_description = cls.context_description
            hunting = cls.hunting_ground
        except Exception:  # noqa: BLE001 - junk attrs refuse
            raise ValueError(
                f"{self.name}: playbook_class gate attrs "
                f"unreadable") from None
        if regime not in ("trend", "range", "both") \
                or session not in ("any", "asia", "london",
                                   "overlap", "newyork", "off") \
                or isinstance(threshold, bool) \
                or not isinstance(threshold, (int, float)) \
                or not math.isfinite(threshold) or threshold < 0 \
                or not isinstance(sweep_flag, bool) \
                or not isinstance(narrative_flag, bool) \
                or not isinstance(description, str) \
                or not description.strip() \
                or not isinstance(context_description, str) \
                or not context_description.strip() \
                or not isinstance(hunting, HuntingGround):
            raise ValueError(
                f"{self.name}: playbook_class declares junk "
                f"gate attrs regime={regime!r} "
                f"session={session!r} "
                f"live_threshold={threshold!r}")
        if self.route not in ROUTES:
            raise ValueError(
                f"{self.name}: undeclared route {self.route!r}")
        for field_name in ("native_tf", "refinement_tf",
                           "trigger_tf"):
            value = getattr(self, field_name)
            if value is None and field_name != "native_tf":
                continue
            if value not in KNOWN_TFS:
                raise ValueError(
                    f"{self.name}: {field_name} {value!r} is not "
                    f"a known clock")
        for field_name in ("manageable", "anchor_independent",
                           "reversal"):
            if not isinstance(getattr(self, field_name), bool):
                raise ValueError(  # noqa: TRY004 - declaration refusal
                    f"{self.name}: {field_name} must be a bool")
        if isinstance(self.validity_bars, bool) \
                or not isinstance(self.validity_bars, int) \
                or not 0 < self.validity_bars <= 100_000:
            raise ValueError(
                f"{self.name}: validity_bars must be a positive int "
                f"<= 100000 (a huge window never expires)")
        if isinstance(self.chase_skip_atr, bool) \
                or not isinstance(self.chase_skip_atr, (int, float)) \
                or not (0.0 <= self.chase_skip_atr <= 2.0):
            raise ValueError(
                f"{self.name}: chase_skip_atr "
                f"{self.chase_skip_atr!r}")
        if self.entry_thesis not in ("limit", "market"):
            raise ValueError(
                f"{self.name}: entry_thesis {self.entry_thesis!r}")
        if self.management_horizon not in (
                "scalp", "intraday", "swing"):
            raise ValueError(
                f"{self.name}: management_horizon "
                f"{self.management_horizon!r}")
        if not isinstance(self.flip_premise, str) \
                or (self.flip_premise
                    and not self.flip_premise.strip()):
            raise ValueError(f"{self.name}: flip_premise must be text")
        studies = self.chart_studies
        if isinstance(studies, list):
            studies = tuple(studies)
            object.__setattr__(self, "chart_studies", studies)
        if not isinstance(studies, tuple) or any(
                not isinstance(x, str)
                or not _NAME_RE.fullmatch(x) for x in studies) \
                or len(set(studies)) != len(studies):
            raise ValueError(
                f"{self.name}: chart_studies must be a tuple of "
                f"study names")
        clocks = self.clocks
        if isinstance(clocks, list):
            clocks = tuple(tuple(pair) if isinstance(
                pair, (list, tuple)) else pair for pair in clocks)
            object.__setattr__(self, "clocks", clocks)
        if not isinstance(clocks, tuple) or any(
                not isinstance(pair, tuple) or len(pair) != 2
                or pair[0] not in CLOCK_ROLES
                or pair[1] not in KNOWN_TFS for pair in clocks) \
                or len({pair[0] for pair in clocks}) \
                != len(clocks):
            raise ValueError(
                f"{self.name}: clocks must be (role, timeframe) "
                f"pairs over the declared roles/clocks")


#: The registry, in canonical display order: the H1-clocked roster
#: first (in signal-path evaluation order), then the native-clock
#: routes.
PLAYBOOK_REGISTRY: tuple[PlaybookSpec, ...] = (
    PlaybookSpec("sweep_reversal", SweepReversalPlaybook, "H1",
                 ROUTE_H1_ROSTER, reversal=True),
    PlaybookSpec("fvg_midline", FVGMidlinePlaybook, "H1",
                 ROUTE_H1_ROSTER),
    PlaybookSpec("trendline_retest", TrendlineRetestPlaybook, "H1",
                 ROUTE_H1_ROSTER),
    PlaybookSpec("fvg_limit", FVGLimitPlaybook, "H1",
                 ROUTE_H1_ROSTER),
    PlaybookSpec("inversion", InversionPlaybook, "H1",
                 ROUTE_H1_ROSTER, reversal=True),
    PlaybookSpec("killzone_open", KillzoneOpenPlaybook, "H1",
                 ROUTE_H1_ROSTER),
    PlaybookSpec("judas_swing", JudasSwingPlaybook, "H1",
                 ROUTE_H1_ROSTER, reversal=True),
    PlaybookSpec("turtle_soup", TurtleSoupPlaybook, "H1",
                 ROUTE_H1_ROSTER, reversal=True),
    PlaybookSpec("v_reversal", VReversalPlaybook, "H1",
                 ROUTE_H1_ROSTER, entry_thesis="market",
                 reversal=True),
    PlaybookSpec("retracement_trap", RetracementTrapPlaybook, "H1",
                 ROUTE_H1_ROSTER, reversal=True),
    PlaybookSpec("order_block", OrderBlockPlaybook, "H1",
                 ROUTE_H1_ROSTER),
    # Range family (§G contract): scenarios GENERATE on H4
    # closes, entries REFINE on H1 closes, D1 is context only.
    # The scheduled §G evaluations are LIVE (owner order
    # 2026-11-25/27); trigger-path membership is retained.
    PlaybookSpec("range_sweep_reclaim", RangeSweepReclaimPlaybook,
                 "H4", ROUTE_RANGE_H4_H1, refinement_tf="H1", trigger_tf="H1",
                 chart_studies=("atr_band",), reversal=True),
    PlaybookSpec("range_qm", RangeQMPlaybook,
                 "H4", ROUTE_RANGE_H4_H1, refinement_tf="H1", trigger_tf="H1",
                 chart_studies=("atr_band",), reversal=True, chase_skip_atr=0.25),
    PlaybookSpec("range_mean_reversion", RangeMeanReversionPlaybook,
                 "H4", ROUTE_RANGE_H4_H1, refinement_tf="H1", trigger_tf="H1",
                 chart_studies=("atr_band",), reversal=True),
    PlaybookSpec("range_compression_breakout",
                 RangeCompressionBreakoutPlaybook,
                 "H4", ROUTE_RANGE_H4_H1, refinement_tf="H1", trigger_tf="H1",
                 entry_thesis="market",
                 chart_studies=("atr_band",)),
    PlaybookSpec("narrative", NarrativePlaybook, "H1",
                 ROUTE_H1_ROSTER),
    # Volatility-expansion family (MarketSituation Pass 7a,
    # SPEC §6.2): vol-state-defined on any of its formation
    # clocks (H4/H1/M15 — the scan threads the clock per
    # evaluation; native_tf is the family's home clock for
    # bare/research use).  Live route since origination
    # (owner order 2026-11-25); entry thesis is market (the
    # premise is the accepted escape / the rejection itself
    # — a resting limit contradicts it).  Horizon intraday
    # (SPEC §6.2).
    PlaybookSpec("vol_expansion_escape", VolExpansionEscapePlaybook,
                 "H1", ROUTE_VOLATILITY_EXPANSION,
                 entry_thesis="market",
                 chart_studies=("bollinger",)),
    PlaybookSpec("vol_failed_expansion", VolFailedExpansionPlaybook,
                 "H1", ROUTE_VOLATILITY_EXPANSION,
                 entry_thesis="market",
                 chart_studies=("bollinger",)),
    # Trend / momentum family (MarketSituation Pass 7b,
    # SPEC §6.1): the trend STATE defined on its formation
    # clocks (H4 intraday / D1 swing — the scan threads the
    # clock per evaluation; native_tf is the family's
    # intraday home clock), entered on the trigger clock
    # one step down.  Live route since origination (owner
    # order 2026-11-25); entry thesis is market (the premise
    # is the trigger turn / the acceleration break itself —
    # a resting limit contradicts it).  The registry horizon
    # is the §6.1 default (intraday); a D1-formed instance
    # declares "swing" on its own signal (the additive
    # declared-horizon read in management_block_for / the
    # book), so its management resolves to the swing policy.
    # chart_studies (Slice S4, audit §3(j)/§4(j)): the
    # family's own geometry study "trend_geometry" — the
    # impulse origin/extreme, defended swing and turn
    # swing (pullback) / the broken swing and origin
    # (acceleration) drawn from the signal's live_context
    # on the formation clock — alongside the ATR band as
    # a volatility-context overlay only.  The earlier
    # comment here claimed chart_studies is empty by
    # declaration; it never was — the specs declared
    # ("atr_band",) — and the claim was wrong in the
    # other direction too: the family DID need a study
    # for its own geometry, which is what trend_geometry
    # is.
    PlaybookSpec("trend_impulse_pullback",
                 TrendImpulsePullbackPlaybook,
                 "H4", ROUTE_TREND_MOMENTUM, trigger_tf="H1",
                 entry_thesis="market",
                 chart_studies=("trend_geometry", "atr_band")),
    PlaybookSpec("trend_momentum_acceleration",
                 TrendMomentumAccelerationPlaybook,
                 "H4", ROUTE_TREND_MOMENTUM, trigger_tf="H1",
                 entry_thesis="market",
                 chart_studies=("trend_geometry", "atr_band")),
    # Auction / value family (MarketSituation Pass 7c, SPEC
    # §6.3): the developing value area defined on its
    # formation clock (H1 — the day's bars; native_tf is
    # the family's formation clock), entered on the
    # trigger clock one step down (M15).  Live route since
    # origination (owner order 2026-11-25); entry thesis is
    # market (the premise is the auction's answer itself —
    # acceptance's retest hold, rejection's first read, the
    # traversal's crossing — a resting limit contradicts
    # it).  Horizon intraday (SPEC §6.3): the registry
    # default, declared here by the absence of an override
    # — every instance is intraday because every sequence
    # is day-bound.
    PlaybookSpec("auction_value_acceptance",
                 AuctionValueAcceptancePlaybook,
                 "H1", ROUTE_AUCTION_VALUE, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("volume_profile",)),
    PlaybookSpec("auction_value_rejection",
                 AuctionValueRejectionPlaybook,
                 "H1", ROUTE_AUCTION_VALUE, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("volume_profile",)),
    PlaybookSpec("auction_lvn_traversal",
                 AuctionLVNTraversalPlaybook,
                 "H1", ROUTE_AUCTION_VALUE, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("volume_profile",)),
    # Mean reversion family (MarketSituation Pass 7d, SPEC
    # §6.4): extension episodes defined on the formation
    # clock (H1 — the developing value area's own clock;
    # native_tf is the family's formation clock), entered
    # on the trigger clocks one and two steps down (M15
    # intraday / M5 scalp — the instance declares its
    # horizon on its own signal, the additive declared-
    # horizon read in management_block_for / the book, so
    # its management resolves per instance).  Live route
    # since origination (owner order 2026-11-25); entry
    # thesis is market (the premise is the stall's turn /
    # the break's first read itself — a resting limit
    # contradicts it).  Horizon intraday by registry
    # default (SPEC §6.4).
    PlaybookSpec("mean_reversion_extension_fade",
                 MeanReversionExtensionFadePlaybook,
                 "H1", ROUTE_MEAN_REVERSION, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("volume_profile",), reversal=True),
    PlaybookSpec("mean_reversion_failed_continuation",
                 MeanReversionFailedContinuationPlaybook,
                 "H1", ROUTE_MEAN_REVERSION, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("volume_profile",), reversal=True),
    # Session / opening range family (MarketSituation Pass
    # 7e, SPEC §6.5): the day's session facts defined on the
    # formation clock (H1 — the day object's own clock;
    # native_tf is the family's formation clock), entered
    # on the trigger clock one step down (M15).  The
    # family's horizon is CONSTANT (intraday, SPEC §6.5 —
    # every sequence is a session object), so no spec
    # declares a horizon and no signal carries one: the
    # registry default resolves management, and the
    # management clock is the formation clock, declared on
    # the signal's context.  Live route since origination
    # (owner order 2026-11-25); entry thesis is market (the
    # premise is the session fact's own resolution — a
    # resting limit contradicts it).  No chart studies: the
    # family's references are session LEVELS (frozen IB /
    # Asia range / prior value), geometry computed from the
    # day itself, not a StudySpec kind.
    PlaybookSpec("session_opening_breakout",
                 SessionOpeningBreakoutPlaybook,
                 "H1", ROUTE_SESSION_RANGE, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("atr_band",)),
    PlaybookSpec("session_opening_failure",
                 SessionOpeningFailurePlaybook,
                 "H1", ROUTE_SESSION_RANGE, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("atr_band",)),
    PlaybookSpec("session_drive_reversal",
                 SessionDriveReversalPlaybook,
                 "H1", ROUTE_SESSION_RANGE, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("atr_band",), reversal=True),
    PlaybookSpec("session_asia_sweep",
                 SessionAsiaSweepPlaybook,
                 "H1", ROUTE_SESSION_RANGE, trigger_tf="M15",
                 entry_thesis="market",
                 chart_studies=("atr_band",)),
    # Native-clock routes: evaluated by dedicated runner paths on
    # their own frames (M5 closes / D1 closes).  They are NOT in
    # the H1 roster — feeding them H1 bars was the qm_m5 defect.
    PlaybookSpec("qm_m5", QMM5Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="scalp", reversal=True, chase_skip_atr=0.25),
    # Consolidated desk (owner order 2026-12-11): the reference
    # bot's QM M15, M15 QM Daily and Levels H4 SUP Buy M15.  All
    # LIVE on the demo (no-shadow order 2026-12-10) — unmeasured,
    # forward live-demo performance is the measurement.
    PlaybookSpec("qm_m15", QMM15Playbook, "M15", ROUTE_NATIVE,
                 management_horizon="scalp", reversal=True, chase_skip_atr=0.25),
    PlaybookSpec("qm_m15_daily", QMM15DailyPlaybook, "M15",
                 ROUTE_NATIVE, management_horizon="intraday",
                 reversal=True, chase_skip_atr=0.25),
    PlaybookSpec("levels_h4_sup_buy", LevelsH4SupBuyPlaybook,
                 "H4", ROUTE_NATIVE, trigger_tf="M15",
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("qm_d1", QMD1Playbook, "D1", ROUTE_NATIVE,
                 management_horizon="swing", reversal=True, chase_skip_atr=0.25),
    PlaybookSpec("levels_qm", LevelsQMPlaybook, "M15", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True, chase_skip_atr=0.25),
    # FvgGold entry shape on M15 (adopted 2026-12-11, A/B
    # gs-fvg-ab-verify): FVG limit at the gap edge, stop beyond
    # the same edge, 1.5R target, BE at +0.5 ATR, pending expiry
    # with zone lifetime — no author score, no EA gates.  Native
    # M15 desk route, like the other M15 reference-bot routes.
    PlaybookSpec("fvg_edge_m15", FVGEdgeM15Playbook, "M15",
                 ROUTE_NATIVE, management_horizon="intraday"),
    # Registered earners (owner order 2026-12-12 07:00 MST:
    # "building everything to actually work — nothing for
    # decorations").  Each measured positive IN COMPOSITION;
    # producers run the exact lane pipelines
    # (playbooks/registered_earners.py, owner_shape.py).
    # MACD momentum stays unregistered: measured -0.046R.
    PlaybookSpec("owner_shape", OwnerShapePlaybook, "M15",
                 ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market"),
    # Owner-method lane 2026-12-12: his gold direction
    # (EMA200 H1+M15) on owner-shape triggers, predeclared
    # variants; +0.049R n=392 halves +/+. Registry 105 -> 106.
    PlaybookSpec("owner_ema_dir", OwnerEmaDirPlaybook, "M15",
                 ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market"),
    PlaybookSpec("breaker_seq", BreakerSeqPlaybook, "M15",
                 ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("two_touch_seq", TwoTouchSeqPlaybook, "M15",
                 ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("mm_displacement", MMDisplacementPlaybook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("kijun_bounce", KijunBouncePlaybook, "M15",
                 ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market"),
    PlaybookSpec("double_top", DoubleTopPlaybook, "H1",
                 ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("sweep_reclaim_a", SweepReclaimAPlaybook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    # Chart-pattern sheet earners (patterns lane 2026-12-12):
    # rectangle_dn_bias +0.610R, diamond_dn +0.228R,
    # abcd_loose_bias +0.379R (thin n=18 caveat on record).
    # Upside mirrors measured dead, never produced.
    PlaybookSpec("rectangle_dn_bias", RectangleDnBiasPlaybook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market"),
    PlaybookSpec("diamond_dn", DiamondDnPlaybook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("abcd_loose_bias", AbcdLooseBiasPlaybook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    # Multi-TF pattern earners (patterns-mtf lane 2026-12-12,
    # owner correction "the H1 bullshit"): pattern x TF shapes,
    # each on its own clock, bias one TF up.  H1 rectangle/
    # diamond/abcd already registered above — not duplicated.
    # Registry 46 -> 57.
    PlaybookSpec("pennant_m5", PennantM5Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="scalp",
                 entry_thesis="market"),
    PlaybookSpec("triple_top_m5", TripleTopM5Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="scalp",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("bump_run_dn_m5", BumpRunDnM5Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="scalp",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("triangle_break_dn_m5",
                 TriangleBreakDnM5Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="scalp",
                 entry_thesis="market"),
    PlaybookSpec("double_top_m15", DoubleTopM15Playbook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("abcd_strict_m15", AbcdStrictM15Playbook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("triangle_break_dn_m15",
                 TriangleBreakDnM15Playbook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market"),
    PlaybookSpec("bump_run_dn_m15", BumpRunDnM15Playbook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("diamond_dn_m15", DiamondDnM15Playbook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("triangle_break_dn_h1",
                 TriangleBreakDnH1Playbook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market"),
    PlaybookSpec("rectangle_dn_h4", RectangleDnH4Playbook,
                 "H4", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market"),
    # Trend-following earners (trend lane 2026-12-12):
    # breakout_hold H1 fixed3 +0.545R PF 1.88; combined M15
    # CHoCH exit +0.223R and ema_bounce M5 trail exit +0.107R
    # managed live by the trend-management organ
    # (live/trend_management.py) — live system = measured system.
    PlaybookSpec("trend_breakout_hold", TrendBreakoutHoldPlaybook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market"),
    PlaybookSpec("trend_combined_choch",
                 TrendCombinedChochPlaybook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market"),
    PlaybookSpec("trend_ema_bounce_trail",
                 TrendEmaBounceTrailPlaybook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday",
                 entry_thesis="market"),
    # OB/breaker midpoint earners (ob-definitions lane
    # 2026-12-12): validity score >= 4, midpoint limit,
    # target max(2R, next liquidity pool) measured at
    # registration.  Limit thesis: entry rests at midpoint.
    PlaybookSpec("ob_midpoint_m15", ObMidpointM15Playbook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("ob_midpoint_h1", ObMidpointH1Playbook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("breaker_midpoint_m15",
                 BreakerMidpointM15Playbook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("breaker_midpoint_h1",
                 BreakerMidpointH1Playbook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    # Roster lane 2026-12-12: roster producers composed with
    # D1+H4 EMA200 hierarchy bias, predeclared variants
    # (scripts/roster_hier_variants.py). fvg_midline hier
    # +0.920R n=66, killzone hier +0.532R n=94, both halves
    # positive, exp above roster base. Registry 106 -> 108.
    PlaybookSpec("fvg_midline_hier", FvgMidlineHierPlaybook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("killzone_hier", KillzoneHierPlaybook,
                 "H1", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # Families lane 2026-12-12: 13 family playbooks measured
    # hierarchically, predeclared (scripts/
    # families_hier_variants.py). auction_value_rejection hier
    # +0.527R n=33 both halves positive, exp above family base
    # +0.189R. Registry 108 -> 109.
    PlaybookSpec("auction_rejection_hier",
                 AuctionRejectionHierPlaybook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # QM/levels lane 2026-12-12: 6 bespoke QM/levels natives
    # measured hierarchically, predeclared (scripts/
    # qmlevels_hier_variants.py, spread-charged QM simulator).
    # qm_m5 hier +0.371R n=325, qm_m15 hier +0.524R n=104,
    # qm_m15_daily hier +0.254R n=66 — all both halves positive,
    # exp above base. Registry 109 -> 112.
    PlaybookSpec("qm_m5_hier", QmM5HierPlaybook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="scalp", reversal=True, chase_skip_atr=0.25),
    PlaybookSpec("qm_m15_hier", QmM15HierPlaybook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="scalp", reversal=True, chase_skip_atr=0.25),
    PlaybookSpec("qm_m15_daily_hier", QmM15DailyHierPlaybook,
                 "M15", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True, chase_skip_atr=0.25),
    # Weakest lane 2026-12-12: fvg_limit earns only on H4
    # (+0.077R n=79 halves +0.006/+0.147 gate-passing;
    # H1/M15 negative).  Registry 64 -> 65.
    PlaybookSpec("fvg_limit_h4", FVGLimitH4Playbook,
                 "H4", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # Hierarchy lane 2026-12-12: shapes dead solo earn in
    # HTF bias -> setup -> LTF trigger sequence (HA included).
    # Registry 65 -> 70.
    PlaybookSpec("macd_hier_m1", MacdHierM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("cisd_ha_hier", CisdHaHierPlaybook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("cloud_hier_m1", CloudHierM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("cloud_ha_hier", CloudHaHierPlaybook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("fib_hier_m1", FibHierM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # Hierarchy2 lane 2026-12-12: remaining single-clock shapes
    # measured hierarchically; 4 earners beat solo both halves.
    # Registry 70 -> 74.
    PlaybookSpec("sweep_reversal_ha_hier",
                 SweepReversalHaHierPlaybook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("inversion_hier_m1", InversionHierM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("qm_m5_hier_m1", QmM5HierM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday", chase_skip_atr=0.25),
    PlaybookSpec("owner_shape_ha_hier",
                 OwnerShapeHaHierPlaybook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # Deadcensus merge 2026-12-12: +3 hierarchy earners
    # (ifvg/stochrsi/rsi-div); registry 74 -> 77.
    PlaybookSpec("ifvg_hier_m1", IfvgHierM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # SMC-depth 2026-12-12: +1 BPR hierarchy earner; 104 -> 105.
    PlaybookSpec("bpr_hier_m1", BprHierM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("rsi_div_counter_m1", RsiDivCounterM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("stochrsi_hier_m1", StochrsiHierM1Playbook,
                 "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # Indicators lane 2026-12-12: +10 hierarchy earners; 77 -> 87.
    PlaybookSpec("rsi_cross_hier_m1", RsiCrossHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("rsi_50_hier_m1", Rsi50HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("stoch_hier_m1", StochHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("cci_hier_m1", CciHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("vwap_hier_m1", VwapHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("poc_hier_m1", PocHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("keltner_hier_m1", KeltnerHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("bb_squeeze_hier_m1", BbSqueezeHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("donchian_hier_m1", DonchianHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("adx_ha_hier", AdxHaHierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # Indicator-depth lane 2026-12-12: +13 earners; 112 -> 125.
    PlaybookSpec("supertrend_hier_m1", SupertrendHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("ema_cross_hier_m1", EmaCrossHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("williams_hier_m1", WilliamsHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("aroon_hier_m1", AroonHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("sar_hier_m1", SarHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("hull_ha_hier", HullHaHierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("roc_hier_m1", RocHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("tsi_hier_m1", TsiHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("ao_hier_m1", AoHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("macd_hist_hier_m1", MacdHistHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("bb_reversion_counter_m1", BbReversionCounterM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("pivot_hier_m1", PivotHierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("obv_ha_hier", ObvHaHierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # Candle-hier lane 2026-12-12: +17 candle hierarchy
    # earners; 87 -> 104. Chart-pattern hierarchy: none.
    PlaybookSpec("bearish_engulfing_h1_hier_m1", BearishEngulfingH1HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("tweezer_top_h1_hier", TweezerTopH1HierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("bearish_engulfing_m15_hier_m1", BearishEngulfingM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("bearish_harami_m15_hier_m1", BearishHaramiM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("bullish_engulfing_m15_ha_hier", BullishEngulfingM15HaHierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("dark_cloud_m15_hier_m1", DarkCloudM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("hanging_man_m15_hier_m1", HangingManM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("marubozu_bearish_m15_hier_m1", MarubozuBearishM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("shooting_star_m15_hier_m1", ShootingStarM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("tweezer_top_m15_hier_m1", TweezerTopM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("ha_three_black_crows_h1_ha_hier", HaThreeBlackCrowsH1HaHierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("ha_bearish_harami_m15_hier_m1", HaBearishHaramiM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("ha_hanging_man_m15_hier_m1", HaHangingManM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("ha_inverted_hammer_m15_ha_hier", HaInvertedHammerM15HaHierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("ha_three_black_crows_m15_hier_m1", HaThreeBlackCrowsM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("ha_three_white_soldiers_m15_ha_hier", HaThreeWhiteSoldiersM15HaHierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("ha_tweezer_top_m15_hier_m1", HaTweezerTopM15HierM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    # Paul setups lane 2026-12-14: +4 additive earners from the
    # Paul-bot setup taxonomy measured in hierarchy (RBS HA
    # +0.232R n=51, left-shoulder H4+M1 +0.377R n=67, fresh
    # HTF level H4 +0.155R n=32, left-shoulder retest counter
    # +0.248R n=39); 125 -> 129.  Nothing removed/replaced.
    PlaybookSpec("rbs_ha_hier", RbsHaHierPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("left_shoulder_h4_m1", LeftShoulderH4M1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("fresh_level_h4", FreshLevelH4Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("left_shoulder_retest_counter_m1", LeftShoulderRetestCounterM1Playbook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    # Remeasure lane 2026-12-15: causal entry mapping collapsed
    # m1_bos expectancy; M5 BOS trigger approach rescued 4 wire
    # earners, additive; 129 -> 133.  Nothing removed/replaced.
    PlaybookSpec("qm_m5_hier_m5bos", QmM5HierM5BosPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", chase_skip_atr=0.25),
    PlaybookSpec("ifvg_hier_m5bos", IfvgHierM5BosPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    PlaybookSpec("ha_bearish_harami_m15_hier_m5bos", HaBearishHaramiM15HierM5BosPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday", reversal=True),
    PlaybookSpec("cci_hier_m5bos", CciHierM5BosPlaybook, "M5", ROUTE_NATIVE,
                 management_horizon="intraday"),
    # Entry-approach lane 2026-12-15: 28 m1_bos wire-fail
    # earners under M1-BOS-close + retest-limit entries; 6
    # wire rescues, additive; 133 -> 139.  M1-close forms
    # scan native M1 (market entry at the BOS close);
    # retest forms rest a limit at the broken swing level.
    # Nothing removed/replaced.
    PlaybookSpec("keltner_hier_m1close", KeltnerHierM1ClosePlaybook,
                 "M1", ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market"),
    PlaybookSpec("ha_bearish_harami_m15_hier_m1close",
                 HaBearishHaramiM15HierM1ClosePlaybook,
                 "M1", ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("bb_reversion_counter_m1close",
                 BbReversionCounterM1ClosePlaybook,
                 "M1", ROUTE_NATIVE, management_horizon="intraday",
                 entry_thesis="market", reversal=True),
    PlaybookSpec("ifvg_hier_retest", IfvgHierRetestPlaybook,
                 "M5", ROUTE_NATIVE, management_horizon="intraday"),
    PlaybookSpec("ha_bearish_harami_m15_hier_retest",
                 HaBearishHaramiM15HierRetestPlaybook,
                 "M5", ROUTE_NATIVE, management_horizon="intraday",
                 reversal=True),
    PlaybookSpec("qm_m5_hier_retest", QmM5HierRetestPlaybook,
                 "M5", ROUTE_NATIVE, management_horizon="intraday",
                 chase_skip_atr=0.25),
)

# Immutable: a mutated _BY_NAME / authority table forges or
# deletes a playbook while PLAYBOOK_NAMES and every census
# count derived from the registry tuple stay unchanged.
_BY_NAME = MappingProxyType({s.name: s
                             for s in PLAYBOOK_REGISTRY})

# Registry integrity, checked at import: a duplicate name would
# silently shadow the earlier spec in _BY_NAME (one of the two
# never routes, both look registered), and a class registered
# twice would double-fire under two names.
if len(_BY_NAME) != len(PLAYBOOK_REGISTRY):
    raise ValueError("duplicate playbook name in PLAYBOOK_REGISTRY")
if len({s.playbook_class for s in PLAYBOOK_REGISTRY}) \
        != len(PLAYBOOK_REGISTRY):
    raise ValueError("playbook class registered more than once")

#: Every registered playbook name, registry order.
PLAYBOOK_NAMES: tuple[str, ...] = tuple(
    s.name for s in PLAYBOOK_REGISTRY)

#: The pure H1-clocked roster specs (no second clock).
ROSTER_SPECS_H1: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY if s.route == ROUTE_H1_ROSTER)

#: The range-family specs (§G H4-generation / H1-refinement).
RANGE_SPECS: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY if s.route == ROUTE_RANGE_H4_H1)

#: The trigger-path roster: every playbook the H1-clocked signal
#: path evaluates when the trigger lifecycle fires — the pure H1
#: roster PLUS the range family (whose scheduled §G evaluation
#: contract above is additional) PLUS the five families
#: (origination, owner order 2026-11-25: their scheduled scans
#: register live setups, and the trigger path routes them under
#: their own routes).  This is the set ``_get_playbooks`` builds,
#: in registry order — ROSTER_SPECS ∪ VOL_SPECS ∪ TREND_SPECS ∪
#: AUCTION_SPECS ∪ REVERSION_SPECS ∪ SESSION_SPECS.  (Named
#: ROSTER_SPECS for continuity with the Phase 1 invariant —
#: extended at Passes 7a, 7b, 7c, 7d and 7e: ROSTER_SPECS ∪
#: NATIVE_SPECS ∪ VOL_SPECS ∪ TREND_SPECS ∪ AUCTION_SPECS ∪
#: REVERSION_SPECS ∪ SESSION_SPECS == the full registry; the
#: only partition NOT on the trigger path is NATIVE_SPECS,
#: whose playbooks run on their own clocks.)
ROSTER_SPECS: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY
    if s.route in (ROUTE_H1_ROSTER, ROUTE_RANGE_H4_H1))

#: The native-clock route specs.
NATIVE_SPECS: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY if s.route == ROUTE_NATIVE)

#: The volatility-expansion family specs (Pass 7a): the
#: scheduled partition — on the trigger path since origination
#: (owner order 2026-11-25); its playbooks ride their own
#: judgment routes.  The registry partition is ROSTER_SPECS
#: ∪ NATIVE_SPECS ∪ VOL_SPECS == the full registry.
VOL_SPECS: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY
    if s.route == ROUTE_VOLATILITY_EXPANSION)

#: The trend / momentum family specs (Pass 7b): the second
#: scheduled partition (on the trigger path since origination,
#: owner order 2026-11-25).  The registry partition is
#: ROSTER_SPECS ∪ NATIVE_SPECS ∪ VOL_SPECS ∪ TREND_SPECS ==
#: the full registry (extended at Pass 7c by AUCTION_SPECS,
#: at Pass 7d by REVERSION_SPECS and at Pass 7e by
#: SESSION_SPECS below).
TREND_SPECS: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY
    if s.route == ROUTE_TREND_MOMENTUM)

#: The auction / value family specs (Pass 7c): the third
#: scheduled partition (on the trigger path since origination,
#: owner order 2026-11-25).  The registry partition is
#: ROSTER_SPECS ∪ NATIVE_SPECS ∪ VOL_SPECS ∪ TREND_SPECS ∪
#: AUCTION_SPECS == the full registry (extended at Pass 7d
#: by REVERSION_SPECS and at Pass 7e by SESSION_SPECS
#: below).
AUCTION_SPECS: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY
    if s.route == ROUTE_AUCTION_VALUE)

#: The mean reversion family specs (Pass 7d): the fourth
#: scheduled partition (on the trigger path since origination,
#: owner order 2026-11-25).  The registry partition is
#: ROSTER_SPECS ∪ NATIVE_SPECS ∪ VOL_SPECS ∪ TREND_SPECS ∪
#: AUCTION_SPECS ∪ REVERSION_SPECS == the full registry
#: (extended at Pass 7e by SESSION_SPECS below).
REVERSION_SPECS: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY
    if s.route == ROUTE_MEAN_REVERSION)

#: The session / opening range family specs (Pass 7e): the
#: fifth scheduled partition (on the trigger path since
#: origination, owner order 2026-11-25).  The registry
#: partition is ROSTER_SPECS ∪ NATIVE_SPECS ∪ VOL_SPECS
#: ∪ TREND_SPECS ∪ AUCTION_SPECS ∪ REVERSION_SPECS ∪
#: SESSION_SPECS == the full registry.
SESSION_SPECS: tuple[PlaybookSpec, ...] = tuple(
    s for s in PLAYBOOK_REGISTRY
    if s.route == ROUTE_SESSION_RANGE)

#: SCORE-FLOOR AUTHORITY, per route (Phase 2, P0-2).  Two scores
#: exist and were conflated in Phase 1 records: the SLEEVE BASE
#: score (a playbook-declared placeholder that ranks sleeves —
#: e.g. QM's documented 60.0, NOT a measured quality score) and
#: the ASYMMETRY score (the computed decision score; its
#: breakdown total is the number decisions actually use).  The
#: config ``min_score = 60.0`` is a legacy default that NO live
#: route applies as a flat floor any more; the floors that DO
#: apply, per route, are:
FLOOR_AUTHORITY = MappingProxyType({
    ROUTE_H1_ROSTER:
        "per-style Asymmetry floors: floor_for(style_key) rows "
        "(total + component minimums) applied to the Asymmetry "
        "total in _run_one_playbook; cfg.min_score is NOT the "
        "roster floor (the flat floor was removed in the "
        "confluence rework)",
    ROUTE_RANGE_H4_H1:
        "live route (owner order 2026-11-25/27): when the "
        "trigger path fires for a range playbook, the route's "
        "OWN floor authority applies — the per-style Asymmetry "
        "floors of _run_one_playbook for the range family, "
        "route-stamped under the playbook's own route (never "
        "the H1 roster's floor)",
    ROUTE_VOLATILITY_EXPANSION:
        "live route (origination, owner order 2026-11-25): "
        "when the trigger path fires for a volatility-"
        "expansion playbook, the route's OWN floor authority "
        "applies — the per-style Asymmetry floors of "
        "_run_one_playbook for the volatility-expansion family, "
        "route-stamped under the playbook's own route (never "
        "the H1 roster's floor)",
    ROUTE_TREND_MOMENTUM:
        "live route (origination, owner order 2026-11-25): "
        "when the trigger path fires for a trend / momentum "
        "playbook, the route's OWN floor authority applies — "
        "the per-style Asymmetry floors of _run_one_playbook "
        "for the trend / momentum family, route-stamped under "
        "the playbook's own route (never the H1 roster's "
        "floor)",
    ROUTE_AUCTION_VALUE:
        "live route (origination, owner order 2026-11-25): "
        "when the trigger path fires for an auction / value "
        "playbook, the route's OWN floor authority applies — "
        "the per-style Asymmetry floors of _run_one_playbook "
        "for the auction / value family, route-stamped under "
        "the playbook's own route (never the H1 roster's "
        "floor)",
    ROUTE_MEAN_REVERSION:
        "live route (origination, owner order 2026-11-25): "
        "when the trigger path fires for a mean reversion "
        "playbook, the route's OWN floor authority applies — "
        "the per-style Asymmetry floors of _run_one_playbook "
        "for the mean reversion family, route-stamped under "
        "the playbook's own route (never the H1 roster's "
        "floor)",
    ROUTE_SESSION_RANGE:
        "live route (origination, owner order 2026-11-25): "
        "when the trigger path fires for a session / opening "
        "range playbook, the route's OWN floor authority "
        "applies — the per-style Asymmetry floors of "
        "_run_one_playbook for the session / opening range "
        "family, route-stamped under the playbook's own route "
        "(never the H1 roster's floor)",
    ROUTE_NATIVE + ":qm_m5":
        "NO score floor (judgment route): the weighed Asymmetry "
        "evidence decides; the sleeve base score (60.0) is a "
        "ranking placeholder and is never a floor input",
    ROUTE_NATIVE + ":qm_d1":
        "MACRO_SWING_OPEN Asymmetry floor (Path B): floor_for "
        "row applied to the Asymmetry total in "
        "_execute_qm_d1_candidate",
})


def decay_exempt(playbook_name: str) -> bool:
    """True when a playbook's route carries NO score floor, so the
    legacy score-decay cancellation must not touch its pendings.

    Step 2 (2026-10-27): decay re-scores on the H1 roster frame
    against ``min_score`` (legacy 60.0) — but the judgment route
    (native qm_m5) has NO floor by FLOOR_AUTHORITY, and native
    playbooks are not even in the H1 roster, so a re-score returns
    "gone" for every native pending and decay cancels it within
    ``score_decay_bars`` H1 closes (the 2026-10-26 4019.16 cancel).
    Exempt routes skip floor-decay until step 4 restores a
    native-frame decay; expiry, bias-flip and invalidation still
    guard the pending.  Roster and range routes keep their floors.
    """
    name = _exact_name(playbook_name)
    if name is None:
        return False
    text = FLOOR_AUTHORITY.get("native:" + name, "")
    return text.startswith("NO score floor")

#: Names the Telegram control surface may manage (kill switch,
#: /config, /playbooks).  Today: every registered playbook.
MANAGEABLE_NAMES: tuple[str, ...] = tuple(
    s.name for s in PLAYBOOK_REGISTRY if s.manageable)


def spec_for(name: str) -> PlaybookSpec | None:
    """The registry entry for ``name`` (None when unregistered
    or not an exact name string)."""
    exact = _exact_name(name)
    return _BY_NAME.get(exact) if exact is not None else None


#: Order routes for the two connected paths outside the registry:
#: hot_scalp runs its own M5 research engine, arrival_zone is the
#: resting-limit path's journal name.  Both are live order routes
#: (owner order 2026-11-25/27), not promotion-gated.
CONNECTED_ORDER_ROUTES = MappingProxyType({
    "hot_scalp": "hot_scalp_promotion",
    "arrival_zone": "resting_limit",
})


def order_route_for(playbook: str) -> str | None:
    """The order route a playbook's orders ride — the playbook's
    OWN route, never an H1 default.

    Registered specs ride their own registry route (native specs
    ride ``<name>_native``); the two connected paths ride their
    own routes above.  An unregistered playbook returns None —
    the caller stamps the playbook's own name as the route label
    (a test stub's orders are still attributable) and must never
    silently fall back to an H1 route: the H1 funnel is gone
    (owner order 2026-11-27)."""
    spec = spec_for(playbook)
    if spec is not None:
        if spec.route == ROUTE_NATIVE:
            return f"{spec.name}_native"
        return spec.route
    exact = _exact_name(playbook)
    return (CONNECTED_ORDER_ROUTES.get(exact)
            if exact is not None else None)


#: Step 18: the management horizons a setup may declare.
MANAGEMENT_HORIZONS: tuple[str, ...] = ("scalp", "intraday", "swing")

#: Step 18: management policies, by id -> version.  A policy is a
#: named, versioned bundle of ESTABLISHED, tested management
#: rules (rulings 2026-10-30 §4: no invented R thresholds, ATR
#: multipliers or point distances):
#: - "fixed_bracket_v1": Step 13's rule set — the placement
#:   bracket only (initial structural stop + broker target; no
#:   profit-lock / breakeven / trail / Chandelier movement).
#: - "ladder_v1" (Slice S1, shared mechanisms): the declared
#:   TP ladder policy — the position banks the declared
#:   ladder's fractions at TP1/TP2 and the runner rides while
#:   its thesis holds (``live/shared_mechanisms``).  qm_m5
#:   rides it (its single neckline target is TP1 of the
#:   declared ladder); the profile is the scalp profile on
#:   the management clock, the partial schedule comes from
#:   the declared ladder, never from the placement bracket.
#: - "standard_v1": the desk's standing TickConfig exactly as
#:   the runner constructs it (earned breakeven, profit lock,
#:   R-trail, Chandelier, tiered partials).
#: - "standard_scalp_v1" / "standard_swing_v1" (MarketSituation
#:   Pass 6, SPEC §7.1): the horizon resolutions.  Their
#:   parameters come ONLY from established rule sets — the
#:   scalp policy is Hot Scalp's own established treatment
#:   (its profile, its earned-by-acceptance profit lock, its
#:   sleeve target hierarchy); the swing policy is the standard
#:   profile read on the D1 management clock with structure
#:   trail and value partials.  Where no established rule set
#:   exists for a horizon parameter, the parameter inherits
#:   standard_v1's value (POLICY_PARAMS says so per policy).
MANAGEMENT_POLICIES = MappingProxyType({
    "fixed_bracket_v1": 1,
    "ladder_v1": 1,
    "standard_v1": 1,
    "standard_scalp_v1": 1,
    "standard_swing_v1": 1,
})

#: MarketSituation Pass 6 (SPEC §7.1): each policy's parameter
#: bundle — the canonical profile style its declared plan is
#: built from, how its profit lock arms, where its partial
#: schedule's targets come from, and whether its plan arms the
#: thesis exit (a parent S2 thesis invalidation exits the
#: position on that evidence).  "inherits_standard" names the
#: fields a horizon policy deliberately takes from standard_v1
#: unchanged (the spec's inheritance rule, stated not hidden).
_POLICY_PARAMS_RAW: dict[str, dict] = {
    "fixed_bracket_v1": {
        "profile_style": None,
        "profit_lock_mode": "none",
        "partial_source": "placement_bracket",
        "thesis_exit": None,
        "inherits_standard": (),
    },
    "ladder_v1": {
        # Slice S1 (shared mechanisms): the declared-ladder
        # policy.  The scalp profile (earned BE, 1.5R backstop,
        # ATR trail) on the management clock; the partial
        # schedule's targets + tiers come from the signal's
        # DECLARED ladder (TP1/TP2 + runner, 50/25/25), never
        # from the placement bracket or the sleeve hierarchy.
        # Profit lock is the standard mode; the thesis exit
        # arms like standard_v1's.
        "profile_style": "scalp",
        "profit_lock_mode": "standard",
        "partial_source": "declared_ladder",
        "thesis_exit": "parent_thesis_invalidation",
        "inherits_standard": ("partial_tiers", "tier_min_volume",
                              "breakeven_backstop_r"),
    },
    "standard_v1": {
        "profile_style": "trend",
        "profit_lock_mode": "standard",
        "partial_source": "tick_tiers",
        "thesis_exit": "parent_thesis_invalidation",
        "inherits_standard": (),
    },
    "standard_scalp_v1": {
        # Hot Scalp's established rule set, lifted: the scalp
        # profile (earned BE, 1.5R backstop, ATR trail), the
        # earned-by-acceptance profit lock (TickConfig's
        # profit_lock_earned_playbooks treatment), and partial
        # targets from the sleeve's own target hierarchy.
        "profile_style": "scalp",
        "profit_lock_mode": "earned_acceptance",
        "partial_source": "sleeve_target_hierarchy",
        "thesis_exit": "parent_thesis_invalidation",
        "inherits_standard": ("partial_tiers", "tier_min_volume",
                              "breakeven_backstop_r"),
    },
    "standard_swing_v1": {
        # The standard profile read on the swing management
        # clock (D1): structure trail, progress windows in D1
        # bars (the XD-4 conversion), partial style "value"
        # (bank at value/zone, per the profile vocabulary).
        "profile_style": "trend",
        "partial_style_override": "value",
        "profit_lock_mode": "standard",
        "partial_source": "tick_tiers",
        "thesis_exit": "parent_thesis_invalidation",
        "inherits_standard": ("partial_tiers", "tier_min_volume",
                              "breakeven_mode",
                              "breakeven_backstop_r",
                              "profit_lock"),
    },
}


#: Immutable, nested: mutating a policy bundle in place would
#: rewire every position managed under that policy id while
#: the registry census still reported the declared policy.
POLICY_PARAMS = MappingProxyType({
    pid: MappingProxyType(params)
    for pid, params in _POLICY_PARAMS_RAW.items()})


def policy_params_for(policy_id: str) -> dict:
    """The Pass 6 parameter bundle for a resolved policy id
    (a copy; {} for an unknown id)."""
    exact = _exact_name(policy_id)
    params = (POLICY_PARAMS.get(exact)
              if exact is not None else None)
    return ({k: copy.deepcopy(v) for k, v in params.items()}
            if params is not None else {})


def management_policy_for_horizon(horizon: str) -> tuple[str, int]:
    """The Pass 6 horizon resolution itself (policy_id,
    version) for a DECLARED horizon — the rule
    management_policy_for applies to a playbook's registry
    horizon, factored out so an instance that declares its
    own horizon (Pass 7b: a D1-formed trend scenario
    declares "swing" on its signal) resolves through the
    SAME rule, never a second table.  qm_m5's ladder policy
    is a NAME resolution, not a horizon one — it does not
    live here and no horizon input can reach it."""
    if horizon == "scalp":
        return ("standard_scalp_v1",
                MANAGEMENT_POLICIES["standard_scalp_v1"])
    if horizon == "swing":
        return ("standard_swing_v1",
                MANAGEMENT_POLICIES["standard_swing_v1"])
    if horizon == "intraday":
        return "standard_v1", MANAGEMENT_POLICIES["standard_v1"]
    # A junk declared horizon is a declaration error, never a
    # silent intraday management of a scalp/swing thesis.
    raise ValueError(f"unknown management horizon {horizon!r}")


def management_policy_for(name: str) -> tuple[str, int]:
    """Resolve a playbook's management policy (policy_id,
    version).  Step 18 resolved only qm_m5's fixed bracket;
    MarketSituation Pass 6 (SPEC §7.1) completes the horizon
    resolution the Step-18 declaration was plumbed for.  Slice
    S1 moves qm_m5 OFF the fixed bracket onto the declared
    ladder (``ladder_v1`` — its single neckline target becomes
    TP1 of a declared ladder; the fixed bracket forbade all
    SL-tightening and carried an empty partial schedule, so no
    runner could ever live there).  The scalp horizon resolves
    to standard_scalp_v1, the swing horizon to
    standard_swing_v1, and intraday keeps standard_v1 with
    byte-identical parameters (the flip renames nothing about
    how an intraday position is managed)."""
    if _exact_name(name) == "qm_m5":
        return "ladder_v1", MANAGEMENT_POLICIES["ladder_v1"]
    return management_policy_for_horizon(
        management_horizon_for(name))


def management_horizon_for(name: str) -> str:
    """Step 18: a playbook's declared management horizon.
    Unregistered names (hot_scalp) declare through their route:
    hot scalp is a scalp system by construction; anything else
    unregistered falls back to the registry default."""
    exact = _exact_name(name)
    spec = _BY_NAME.get(exact) if exact is not None else None
    if spec is not None:
        return spec.management_horizon
    return "scalp" if exact == "hot_scalp" else "intraday"


def native_tf_of(name: str) -> str | None:
    """A playbook's native clock (None when unregistered)."""
    spec = spec_for(name)
    return spec.native_tf if spec is not None else None


def trigger_tf_of(name: str) -> str | None:
    """A playbook's own entry clock: its declared trigger_tf,
    else its native clock (None when unregistered — the
    caller falls back to the fire's entry clock, never to
    H1 by default)."""
    spec = spec_for(name)
    if spec is None:
        return None
    return spec.trigger_tf or spec.native_tf
