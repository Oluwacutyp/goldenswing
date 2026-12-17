"""GoldenSwing playbooks (Phase 9).

One AWARE system, multiple entry playbooks.  Each playbook owns its
setup detection, trigger, stop/target/exit policy and base quality
score — no playbook reaches into another's machinery.  The confluence
engine (goldenswing.confluence) collects candidates from all playbooks,
ranks them by confluence, and journals every decision like a trader's
log.

The iron rule: a playbook keeps the EXACT entry/exit machinery it was
validated with.  Mixing a trigger from one playbook with exits from
another is a new experiment, not a refactor.
"""
from .base import (Candidate, EngineContext, Playbook, PlaybookVerdict,
                   evaluate_all_playbooks, snapshot_trigger_context)
from .fvg_edge_m15 import FVGEdgeM15Playbook
from .fvg_limit import FVGLimitH4Playbook, FVGLimitPlaybook
from .hierarchy import (CisdHaHierPlaybook, CloudHaHierPlaybook,
                        CloudHierM1Playbook, FibHierM1Playbook,
                        InversionHierM1Playbook, MacdHierM1Playbook, OwnerShapeHaHierPlaybook, QmM5HierM1Playbook, IfvgHierM1Playbook, BprHierM1Playbook, RsiDivCounterM1Playbook, StochrsiHierM1Playbook, RsiCrossHierM1Playbook, Rsi50HierM1Playbook, StochHierM1Playbook, CciHierM1Playbook, VwapHierM1Playbook, PocHierM1Playbook, KeltnerHierM1Playbook, BbSqueezeHierM1Playbook, DonchianHierM1Playbook, AdxHaHierPlaybook, SupertrendHierM1Playbook, EmaCrossHierM1Playbook, WilliamsHierM1Playbook, AroonHierM1Playbook, SarHierM1Playbook, HullHaHierPlaybook, RocHierM1Playbook, TsiHierM1Playbook, AoHierM1Playbook, MacdHistHierM1Playbook, BbReversionCounterM1Playbook, PivotHierM1Playbook, ObvHaHierPlaybook, BearishEngulfingH1HierM1Playbook, TweezerTopH1HierPlaybook, BearishEngulfingM15HierM1Playbook, BearishHaramiM15HierM1Playbook, BullishEngulfingM15HaHierPlaybook, DarkCloudM15HierM1Playbook, HangingManM15HierM1Playbook, MarubozuBearishM15HierM1Playbook, ShootingStarM15HierM1Playbook, TweezerTopM15HierM1Playbook, HaThreeBlackCrowsH1HaHierPlaybook, HaBearishHaramiM15HierM1Playbook, HaHangingManM15HierM1Playbook, HaInvertedHammerM15HaHierPlaybook, HaThreeBlackCrowsM15HierM1Playbook, HaThreeWhiteSoldiersM15HaHierPlaybook, HaTweezerTopM15HierM1Playbook, QmM5HierM5BosPlaybook, IfvgHierM5BosPlaybook, HaBearishHaramiM15HierM5BosPlaybook, CciHierM5BosPlaybook, KeltnerHierM1ClosePlaybook, HaBearishHaramiM15HierM1ClosePlaybook, BbReversionCounterM1ClosePlaybook, IfvgHierRetestPlaybook, HaBearishHaramiM15HierRetestPlaybook, QmM5HierRetestPlaybook,
                        SweepReversalHaHierPlaybook)
from .fvg_midline import FVGMidlinePlaybook
from .inversion import InversionPlaybook
from .judas_swing import JudasSwingPlaybook
from .killzone_open import KillzoneOpenPlaybook
from .levels_qm import LevelsQMPlaybook
from .macd_momentum import MacdMomentumPlaybook
from .narrative import NarrativePlaybook
from .order_block import OrderBlockPlaybook
from .owner_shape import OwnerEmaDirPlaybook, OwnerShapePlaybook
from .paul_setups import (FreshLevelH4Playbook,
                          LeftShoulderH4M1Playbook,
                          LeftShoulderRetestCounterM1Playbook,
                          RbsHaHierPlaybook)
from .registered_earners import (AbcdLooseBiasPlaybook,
                                 AbcdStrictM15Playbook,
                                 BreakerMidpointH1Playbook, FvgMidlineHierPlaybook,
                                 KillzoneHierPlaybook,
                                 AuctionRejectionHierPlaybook, QmM5HierPlaybook,
                                 QmM15HierPlaybook, QmM15DailyHierPlaybook,
                                 BreakerMidpointM15Playbook,
                                 BreakerSeqPlaybook,
                                 BumpRunDnM15Playbook,
                                 BumpRunDnM5Playbook,
                                 DiamondDnM15Playbook,
                                 DiamondDnPlaybook,
                                 DoubleTopM15Playbook,
                                 DoubleTopPlaybook,
                                 KijunBouncePlaybook,
                                 MMDisplacementPlaybook,
                                 PennantM5Playbook,
                                 ObMidpointH1Playbook,
                                 ObMidpointM15Playbook,
                                 RectangleDnBiasPlaybook,
                                 RectangleDnH4Playbook,
                                 SweepReclaimAPlaybook,
                                 TriangleBreakDnH1Playbook,
                                 TriangleBreakDnM15Playbook,
                                 TriangleBreakDnM5Playbook,
                                 TripleTopM5Playbook,
                                 TwoTouchSeqPlaybook)
from .levels_h4 import LevelsH4SupBuyPlaybook
from .trend_following import (TrendBreakoutHoldPlaybook,
                              TrendCombinedChochPlaybook,
                              TrendEmaBounceTrailPlaybook)
from .qm_d1 import QMD1Playbook
from .qm_m15 import QMM15Playbook
from .qm_m15_daily import QMM15DailyPlaybook
from .qm_m5 import QMM5Playbook
from .range_regime import (
    RANGE_PLAYBOOKS,
    RangeCompressionBreakoutPlaybook,
    RangeMeanReversionPlaybook,
    RangeQMPlaybook,
    RangeSweepReclaimPlaybook,
)
from .retracement_trap import RetracementTrapPlaybook
from .sweep_reversal import SweepReversalPlaybook
from .trendline_retest import TrendlineRetestPlaybook
from .turtle_soup import TurtleSoupPlaybook
from .v_reversal import VReversalPlaybook
from .auction_value import (
    AUCTION_PLAYBOOKS,
    AuctionLVNTraversalPlaybook,
    AuctionValueAcceptancePlaybook,
    AuctionValueRejectionPlaybook,
)
from .mean_reversion import (
    REVERSION_PLAYBOOKS,
    MeanReversionExtensionFadePlaybook,
    MeanReversionFailedContinuationPlaybook,
)
from .session_range import (
    SESSION_PLAYBOOKS,
    SessionAsiaSweepPlaybook,
    SessionDriveReversalPlaybook,
    SessionOpeningBreakoutPlaybook,
    SessionOpeningFailurePlaybook,
)
from .trend_momentum import (
    TREND_PLAYBOOKS,
    TrendImpulsePullbackPlaybook,
    TrendMomentumAccelerationPlaybook,
)
from .vol_expansion import (
    VOL_PLAYBOOKS,
    VolExpansionEscapePlaybook,
    VolFailedExpansionPlaybook,
)

__all__ = [
    "RbsHaHierPlaybook", "LeftShoulderH4M1Playbook",
    "FreshLevelH4Playbook",
    "LeftShoulderRetestCounterM1Playbook",
    "Candidate",
    "EngineContext",
    "Playbook",
    "PlaybookVerdict",
    "evaluate_all_playbooks",
    "snapshot_trigger_context",
    "SweepReversalPlaybook",
    "TurtleSoupPlaybook",
    "FVGEdgeM15Playbook",
    "FVGMidlinePlaybook",
    "FVGLimitH4Playbook", "FVGLimitPlaybook",
    "MacdHierM1Playbook", "CisdHaHierPlaybook",
    "InversionHierM1Playbook", "QmM5HierM1Playbook",
    "OwnerShapeHaHierPlaybook",
    "CloudHierM1Playbook", "CloudHaHierPlaybook",
    "FibHierM1Playbook", "SweepReversalHaHierPlaybook",
    "IfvgHierM1Playbook", "BprHierM1Playbook", "QmM5HierM5BosPlaybook", "IfvgHierM5BosPlaybook", "HaBearishHaramiM15HierM5BosPlaybook", "CciHierM5BosPlaybook", "KeltnerHierM1ClosePlaybook", "HaBearishHaramiM15HierM1ClosePlaybook", "BbReversionCounterM1ClosePlaybook", "IfvgHierRetestPlaybook", "HaBearishHaramiM15HierRetestPlaybook", "QmM5HierRetestPlaybook", "RsiDivCounterM1Playbook",
    "StochrsiHierM1Playbook", "RsiCrossHierM1Playbook", "Rsi50HierM1Playbook", "StochHierM1Playbook", "CciHierM1Playbook", "VwapHierM1Playbook", "PocHierM1Playbook", "KeltnerHierM1Playbook", "BbSqueezeHierM1Playbook", "DonchianHierM1Playbook", "AdxHaHierPlaybook", "SupertrendHierM1Playbook", "EmaCrossHierM1Playbook", "WilliamsHierM1Playbook", "AroonHierM1Playbook", "SarHierM1Playbook", "HullHaHierPlaybook", "RocHierM1Playbook", "TsiHierM1Playbook", "AoHierM1Playbook", "MacdHistHierM1Playbook", "BbReversionCounterM1Playbook", "PivotHierM1Playbook", "ObvHaHierPlaybook", "BearishEngulfingH1HierM1Playbook", "TweezerTopH1HierPlaybook", "BearishEngulfingM15HierM1Playbook", "BearishHaramiM15HierM1Playbook", "BullishEngulfingM15HaHierPlaybook", "DarkCloudM15HierM1Playbook", "HangingManM15HierM1Playbook", "MarubozuBearishM15HierM1Playbook", "ShootingStarM15HierM1Playbook", "TweezerTopM15HierM1Playbook", "HaThreeBlackCrowsH1HaHierPlaybook", "HaBearishHaramiM15HierM1Playbook", "HaHangingManM15HierM1Playbook", "HaInvertedHammerM15HaHierPlaybook", "HaThreeBlackCrowsM15HierM1Playbook", "HaThreeWhiteSoldiersM15HaHierPlaybook", "HaTweezerTopM15HierM1Playbook",
    "TrendlineRetestPlaybook",
    "LevelsH4SupBuyPlaybook",
    "QMD1Playbook",
    "QMM15DailyPlaybook",
    "QMM15Playbook",
    "QMM5Playbook",
    "RANGE_PLAYBOOKS",
    "RangeSweepReclaimPlaybook",
    "RangeQMPlaybook",
    "RangeMeanReversionPlaybook",
    "RangeCompressionBreakoutPlaybook",
    "VOL_PLAYBOOKS",
    "VolExpansionEscapePlaybook",
    "VolFailedExpansionPlaybook",
    "TREND_PLAYBOOKS",
    "TrendImpulsePullbackPlaybook",
    "TrendMomentumAccelerationPlaybook",
    "AUCTION_PLAYBOOKS",
    "AuctionValueAcceptancePlaybook",
    "AuctionValueRejectionPlaybook",
    "AuctionLVNTraversalPlaybook",
    "REVERSION_PLAYBOOKS",
    "MeanReversionExtensionFadePlaybook",
    "MeanReversionFailedContinuationPlaybook",
    "SESSION_PLAYBOOKS",
    "SessionOpeningBreakoutPlaybook",
    "SessionOpeningFailurePlaybook",
    "SessionDriveReversalPlaybook",
    "SessionAsiaSweepPlaybook",
    "VReversalPlaybook",
    "RetracementTrapPlaybook",
    "InversionPlaybook",
    "JudasSwingPlaybook",
    "OrderBlockPlaybook",
    "KillzoneOpenPlaybook",
    "LevelsQMPlaybook",
    "MacdMomentumPlaybook",
    "OwnerEmaDirPlaybook",
    "OwnerShapePlaybook",
    "BreakerSeqPlaybook",
    "TwoTouchSeqPlaybook",
    "MMDisplacementPlaybook",
    "KijunBouncePlaybook",
    "DoubleTopPlaybook",
    "SweepReclaimAPlaybook",
    "RectangleDnBiasPlaybook",
    "DiamondDnPlaybook",
    "AbcdLooseBiasPlaybook",
    "PennantM5Playbook",
    "TripleTopM5Playbook",
    "BumpRunDnM5Playbook",
    "TriangleBreakDnM5Playbook",
    "DoubleTopM15Playbook",
    "AbcdStrictM15Playbook",
    "TriangleBreakDnM15Playbook",
    "BumpRunDnM15Playbook",
    "DiamondDnM15Playbook",
    "TriangleBreakDnH1Playbook",
    "RectangleDnH4Playbook",
    "TrendBreakoutHoldPlaybook",
    "TrendCombinedChochPlaybook",
    "TrendEmaBounceTrailPlaybook",
    "ObMidpointM15Playbook",
    "ObMidpointH1Playbook",
    "BreakerMidpointM15Playbook",
    "BreakerMidpointH1Playbook", "FvgMidlineHierPlaybook",
    "KillzoneHierPlaybook", "AuctionRejectionHierPlaybook",
    "QmM5HierPlaybook", "QmM15HierPlaybook",
    "QmM15DailyHierPlaybook",
    "NarrativePlaybook",
]


# Export integrity, checked at import: a duplicate or missing
# __all__ entry is a second/absent identity for a playbook
# class while the registry census reads its own list (round8).
if len(set(__all__)) != len(__all__) or any(
        name not in globals() for name in __all__):
    raise ValueError("playbooks __all__ has duplicate/missing names")
# An aliased export (two names, one class object) is a
# second census identity for one playbook (census8a).
if len({id(globals()[name]) for name in __all__}) != len(__all__):
    raise ValueError("playbooks __all__ aliases one object twice")
