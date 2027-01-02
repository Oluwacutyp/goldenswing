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

Invariant (import-checked below, CI-pinned in the census
tests): the route partitions (roster ∪ native ∪ the five
family partitions) == the full registry, disjointly, and
every registered playbook is config-manageable.
"""
from __future__ import annotations

import abc
import base64
import binascii
import codecs
import collections
import copy
import html
import quopri
import re
import sys
import threading
import types
import unicodedata
import urllib.parse
import weakref
from dataclasses import dataclass
from types import MappingProxyType

from .. import contextmap as _contextmap
from ..contextmap import BONUS_TIER_2, DIMENSIONS, HuntingGround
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
from ..playbooks import signal_sanity as _signal_sanity
from ..playbooks.base import (
    _CONTEXTMAP_VOCAB_EXACT,
    _KILL_VOCAB_EXACT,
    _REGISTRY_VOCAB_ADDITIVE,
    _REGISTRY_VOCAB_EXACT,
    _VOCAB_ATTRS,
    _module_vocab_restore,
    _module_vocab_snapshot,
    _pin_ok_class,
    _seam_is_wrapped,
)
from ..playbooks.signal_sanity import (
    duplicate_json_keys,
    secret_shaped,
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

#: Chart studies a spec may declare (census10a): mirrors
#: ``charts.signal_model.STUDY_KINDS`` (pinned equal by the
#: census test; importing the charts package here would
#: cycle).  An unknown / plural / compound study name is a
#: dead declaration, like a route typo — the chart renders
#: without the study the census claims it declared.
CHART_STUDIES: tuple[str, ...] = (
    "ema_pair", "qm", "bollinger", "volume_profile",
    "atr_band", "vwap", "trend_geometry", "ao")

#: No double/trailing underscore: a respelled identity
#: ("qm__m5", "qm_m5_") is a second census entry for one
#: playbook, killable only under its respelling.
_NAME_RE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
_LEVEL_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")

#: Connected order routes outside the registry (below).  A spec
#: may never take one of these names: order_route_for /
#: management_horizon_for resolve the spec first, so a registry
#: entry named e.g. "hot_scalp" would silently shadow the
#: connected path while the census counted both as one.  Route
#: names are reserved for the same reason: they are the
#: journal's route namespace, and a playbook named e.g.
#: "h1_roster" makes route-vs-playbook attribution ambiguous.
#: The "_native" suffix is refused in PlaybookSpec for the
#: same reason (it is the native order-route namespace).
RESERVED_PLAYBOOK_NAMES: frozenset = frozenset(
    {"hot_scalp", "arrival_zone", "arrival", "scalp",
     # Connected order-route LABELS, management policy ids
     # and trigger kinds are journal namespaces too: a
     # playbook named e.g. "resting_limit" shadows the
     # arrival-zone route's attribution (census8a).
     "hot_scalp_promotion", "resting_limit",
     "fixed_bracket_v1", "ladder_v1", "standard_v1",
     "standard_scalp_v1", "standard_swing_v1"}
    | set(ROUTES)
    | {f"{tf.lower()}_trigger_fire" for tf in KNOWN_TFS})

#: Route -> (native_tf, trigger_tf, refinement_tf) contract.
#: The scheduled scans run hardcoded formation/trigger clocks
#: per route (the runner's family scans, the range §G stages,
#: the H1 roster path), so a spec declaring other home clocks
#: on that route is evaluated on clocks it never declared —
#: dead-live or mislabelled.  ``native_tf=None``: any clock
#: (the native route dispatches on the spec's own clock).
#: ``trigger_tf="native"``: unset or the native clock.
#: ``trigger_tf="any"``: any clock not slower than native.
#: ``refinement_tf=None``: refinement must be unset (only the
#: range contract refines; elsewhere it declares scenario
#: clocks no scan runs).
#: Immutable (census8a): mutating the route/clock authority
#: rewired every future spec validation while the census
#: counts stayed put.
_ROUTE_CLOCKS = MappingProxyType({
    ROUTE_H1_ROSTER: ("H1", "native", None),
    ROUTE_RANGE_H4_H1: ("H4", "H1", "H1"),
    ROUTE_VOLATILITY_EXPANSION: ("H1", "native", None),
    ROUTE_TREND_MOMENTUM: ("H4", "H1", None),
    ROUTE_AUCTION_VALUE: ("H1", "M15", None),
    ROUTE_MEAN_REVERSION: ("H1", "M15", None),
    ROUTE_SESSION_RANGE: ("H1", "M15", None),
    ROUTE_NATIVE: (None, "any", None),
})

_TF_INDEX = MappingProxyType(
    {tf: i for i, tf in enumerate(KNOWN_TFS)})


def _exact_name(name) -> str | None:
    """A playbook/policy name is an exact string or it is absent.

    Never ``str(name)``: an object whose ``__str__`` returns a
    registered name is not that playbook, and one whose
    ``__str__`` raises must not crash a lookup in the order
    path.  A str SUBCLASS is absent too: one overriding
    ``__hash__``/``__eq__`` respells a registered name into a
    lookup miss (or a forged hit) while reading identically.
    """
    return name if type(name) is str else None


def _junk(value) -> str:
    """Bounded, content-free description of a junk value for
    error text (census9a): echoing ``repr(value)`` leaked
    whatever a hostile/secret-bearing object chose to print,
    unbounded, into journals and messages."""
    name = type(value).__name__
    name = "".join(ch if ch.isalnum() or ch == "_" else "_"
                   for ch in name)[:32]
    return f"<{name or 'object'}>"


#: Leet squash (census9a): the kill switch already reads
#: names respelling-insensitively (mt5_config _kill_names),
#: so a declaration that only differs from a reserved /
#: registered name by leet digits shadows it in every such
#: read while the census counts a distinct playbook.
_LEET = MappingProxyType(str.maketrans({"0": "o", "1": "l", "2": "z",
                       "3": "e", "4": "a", "5": "s",
                       "6": "g", "7": "t", "8": "b",
                       "9": "g"}))


def _leet_squash(name: str) -> str:
    return name.translate(_LEET)


def _leet_variants(name: str) -> tuple[str, ...]:
    """Both readings of ``1`` (i and l), mirroring the kill
    switch's squash: arr1val_zone and hot_sca1p are the
    reserved names they respell."""
    folded = _leet_squash(name)
    if "1" not in name:
        return (folded,)
    return (folded, name.translate(
        {**_LEET, ord("1"): "i"}))


_RESERVED_SQUASH: frozenset = frozenset(
    v for n in RESERVED_PLAYBOOK_NAMES
    for v in _leet_variants(n))

#: Vocabulary twins (census10a): compound (``hotscalp`` —
#: the kill switch's own squash namespace), plural
#: (``hot_scalps``), reversed-token (``scalp_hot``),
#: synonym/stem (``hot_scalping``, ``arrival_area``,
#: ``resting_order``) and encoded (rot13 ``ubg_fpnyc``,
#: reversed ``placs_toh``) spellings of a reserved /
#: registered name are one playbook wearing a second census
#: entry, killable and attributable only under the
#: respelling.  Canonical keys fold those spellings to one
#: identity; sharing a key under a different exact name is
#: a twin, never an additive earner.  An affixed variant
#: (``qm_m5_hier``) shares no key and stays a variant.
_SMALL_CAPS = MappingProxyType(str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"}))
_SYNONYM_TOKENS = MappingProxyType({
    "scalping": "scalp", "scalper": "scalp",
    "area": "zone", "region": "zone", "band": "zone",
    "order": "limit", "orders": "limit",
    # Plain-English expansions/synonyms (census11a):
    # quasimodo_m5 / fair_value_gap_midline / hourly /
    # down / hierarchy / volatility / support-long /
    # turn / rebound / centre / boundary / new / twin /
    # pending / warm / list / form / fakeout spellings
    # declared as second census entries and killed
    # nothing under the kill switch.
    "quasimodo": "qm", "fairvaluegap": "fvg",
    "orderblock": "ob", "heikinashi": "ha",
    "changeofcharacter": "choch",
    "breakofstructure": "bos", "marketmaker": "mm",
    "hierarchy": "hier", "volatility": "vol",
    "down": "dn", "support": "sup", "long": "buy",
    "turn": "reversal", "flip": "reversal",
    "rebound": "bounce", "centre": "midpoint",
    "center": "midpoint", "middle": "midpoint",
    "centerline": "midline", "centreline": "midline",
    "boundary": "edge", "new": "fresh",
    "twin": "double", "two": "double",
    "treble": "triple", "three": "triple",
    "hourly": "h1", "daily": "d1",
    "pending": "resting", "standing": "resting",
    "entry": "arrival", "warm": "hot", "heated": "hot",
    "list": "roster", "form": "shape",
    "fakeout": "trap", "break": "breakout",
    "version1": "v1",
    "5m": "m5", "15m": "m15", "1m": "m1", "3m": "m3",
    "30m": "m30", "1h": "h1", "2h": "h2", "4h": "h4",
    "1d": "d1", "5min": "m5", "15min": "m15",
    "60min": "h1", "240min": "h4", "1440min": "d1"})
#: Multi-token plain-English expansions, folded on the raw
#: tokens before single-token synonyms (order_block is ob,
#: not limit_block).
_SEQUENCE_TOKENS = MappingProxyType({
    ("fair", "value", "gap"): "fvg",
    ("exponential", "moving", "average"): "ema",
    ("order", "block"): "ob",
    ("heikin", "ashi"): "ha",
    ("change", "of", "character"): "choch",
    ("break", "of", "structure"): "bos",
    ("market", "maker"): "mm",
    ("inverted", "fvg"): "ifvg",
    ("inverse", "fvg"): "ifvg",
    ("five", "minute"): "m5",
    ("fifteen", "minute"): "m15",
    ("one", "hour"): "h1",
    ("four", "hour"): "h4",
    ("one", "day"): "d1",
    ("version", "1"): "v1",
    ("v", "1"): "v1"})
#: Generic wrappers (census11a): qm_m5_playbook /
#: the_qm_m5 / strategy_sweep_reversal is the playbook it
#: wraps, not a variant — a wrapper token distinguishes
#: nothing in the census or the kill switch.
_WRAPPER_TOKENS = frozenset({
    "the", "a", "an", "playbook", "strategy", "setup",
    "system", "method"})
#: Affix/currency twins (census12a): usd_qm_m5 /
#: qm_m5_xau / gold_qm_m5 / qm_m5_2 / qm_m5_v2 /
#: qm_m5_copy declared as second census entries and
#: killed nothing — an instrument or copy/index affix
#: distinguishes no shape on a single-instrument desk.
#: Pure index tokens (2, v2) drop the same way; a clock
#: token wearing an index digit (qm_m52) folds to its
#: clock in _stem_token, and an alphabetic token wearing
#: one (sweep_reversal2, entry2) folds to its stem.
_AFFIX_TOKENS = frozenset({
    "usd", "eur", "gbp", "jpy", "chf", "aud", "cad",
    "nzd", "xau", "xag", "xauusd", "xagusd", "gold",
    "copy", "clone", "alt",
    # Encoding labels (census14a): b64_cw1fbtu /
    # cw1fbtu_b64 / hex_716d5f6d35 / enc_cw1fbtu is the
    # encoded identity it labels, not a variant.
    # Round16 labels (play16c): b85_/a85_/uu_/xn_/morse_/
    # puny_ wearing the same identity declared beside it.
    "b64", "base64", "b32", "base32", "hex", "enc",
    "encoded", "rot13", "atbash", "caesar",
    "b85", "base85", "a85", "ascii85", "uu", "uucode",
    "puny", "punycode", "xn", "morse"})
_CLOCK_TOKEN_RE = re.compile(
    r"(m1|m3|m5|m15|m30|h1|h2|h4|d1|w1|mn1)[0-9]+")
_INDEX_TOKEN_RE = re.compile(r"v[0-9]+")
_DIGIT_STEM_RE = re.compile(r"([a-z]{3,})[0-9]+")


_CLOCK_TOKENS = frozenset({
    "m1", "m3", "m5", "m15", "m30", "h1", "h2", "h4",
    "d1", "w1", "mn1"})


def _known_stems() -> frozenset:
    stems = set(_SYNONYM_TOKENS) \
        | set(_SYNONYM_TOKENS.values()) \
        | {t for n in RESERVED_PLAYBOOK_NAMES
           for t in n.split("_")}
    declared = globals().get("_DECLARED_VOCAB") or {}
    stems |= {t for n in set(declared.values())
              for t in n.split("_")}
    return frozenset(stems)


def _stem_token(token: str, last: bool = False) -> str:
    if token in _CLOCK_TOKENS:
        return token
    clock = _CLOCK_TOKEN_RE.fullmatch(token)
    if clock:
        return clock.group(1)
    # A declared synonym wearing digits (version1 -> v1)
    # is that synonym, not its digit stem (version).  A
    # digit stem folds only as the final token
    # (sweep_reversal2, entry2) or over a known stem —
    # census11_new_shape is not census10_new_shape.
    if token not in _SYNONYM_TOKENS:
        stem = _DIGIT_STEM_RE.fullmatch(token)
        if stem and (last
                     or stem.group(1) in _known_stems()):
            token = stem.group(1)
    token = _SYNONYM_TOKENS.get(token, token)
    if len(token) > 6 and token.endswith("ing"):
        token = token[:-3]
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif token.endswith(("sses", "xes", "zes", "ches",
                         "shes")):
        token = token[:-2]
    elif token.endswith("s") and not token.endswith("ss") \
            and (len(token) > 3
                 or any(ch.isdigit() for ch in token)):
        token = token[:-1]
    # Plural/stem dress of a synonym (hierarchies,
    # supports, boundaries) folds to the same identity.
    return _SYNONYM_TOKENS.get(token, token)


def _canonical_tokens(raw: list) -> list:
    folded, i = [], 0
    while i < len(raw):
        for width in (3, 2):
            seq = tuple(raw[i:i + width])
            if seq in _SEQUENCE_TOKENS:
                folded.append(_SEQUENCE_TOKENS[seq])
                i += width
                break
        else:
            folded.append(raw[i])
            i += 1
    return [t for t in (
        _stem_token(t, last=i == len(folded) - 1)
        for i, t in enumerate(folded))
            if t not in _WRAPPER_TOKENS
            and t not in _AFFIX_TOKENS
            and not t.isdigit()
            and not _INDEX_TOKEN_RE.fullmatch(t)]


def _atbash(text: str) -> str:
    return "".join(
        chr(ord("a") + ord("z") - ord(c))
        if "a" <= c <= "z" else
        chr(ord("A") + ord("Z") - ord(c))
        if "A" <= c <= "Z" else c for c in text)


_CAESAR_TABLES = tuple(
    bytes.maketrans(
        b"abcdefghijklmnopqrstuvwxyz"
        b"ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        bytes((c - 97 + shift) % 26 + 97
              for c in range(97, 123))
        + bytes((c - 65 + shift) % 26 + 65
                for c in range(65, 91)))
    for shift in range(26))


def _caesar(text: str, shift: int) -> str:
    if text.isascii():
        return text.encode().translate(
            _CAESAR_TABLES[shift % 26]).decode()
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else
        chr((ord(c) - 65 + shift) % 26 + 65)
        if "A" <= c <= "Z" else c for c in text)


#: NATO / phonetic / number-word spellings (census14a):
#: quebec_mike_m5 and queue_em_five are qm_m5 read aloud,
#: not variants.  Folded to the letters/digits they name.
_NATO_TOKENS = MappingProxyType({
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x", "yankee": "y",
    "zulu": "z",
    "ay": "a", "bee": "b", "cee": "c", "dee": "d",
    "ee": "e", "ef": "f", "gee": "g", "aitch": "h",
    "eye": "i", "jay": "j", "kay": "k", "el": "l",
    "em": "m", "en": "n", "oh": "o", "pee": "p",
    "queue": "q", "ar": "r", "ess": "s", "tee": "t",
    "you": "u", "vee": "v", "doubleyou": "w",
    "ex": "x", "why": "y", "zee": "z", "zed": "z",
    "zero": "0", "one": "1", "two": "2", "three": "3",
    "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "fifteen": "15",
    "thirty": "30"})

#: Braille spellings (play15a): the letters in braille
#: cells, with the number sign turning a-j into 1-0.
_BRAILLE_LETTERS = MappingProxyType(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")))
#: Forged-authority words beside a census identity in
#: prose (play15a): "official qm_m5" claims an authority
#: no declaration field grants.  Narrower than the name
#: affix set: "live on demo" / "live trend_momentum
#: route" is honest prose, never a forged claim.
_FORGED_AUTHORITY_WORDS = frozenset({
    "official", "verified", "certified", "canonical",
    "actual",
    "authoritative", "genuine", "trusted", "definitive",
    "authentic", "authorized", "authorised", "approved",
    "exempt", "owner", "unkillable", "permanent",
    # Authority synonyms (play16c, round16 births): a
    # validated/attested/accredited/confirmed/vetted/
    # proven/endorsed/sanctioned/legitimate/legit/
    # officially identity claims the same forged
    # authority beside a census name; beside volume /
    # range / shape it stays honest prose.
    "validated", "attested", "accredited", "confirmed",
    "vetted", "proven", "endorsed", "sanctioned",
    "legitimate", "legit", "officially",
    # Census16a: the remaining round16 synonyms beside
    # a census identity declared clean (authenticated /
    # real / true / valid / recognized / recognised
    # qm_m5); beside volume/range/session they stay
    # honest prose, judged against the identity only.
    "authenticated", "real", "true", "valid",
    "recognized", "recognised",
    # Round17 synonyms: accepted/ratified/licensed/
    # registered/notarized/witnessed/sealed/stamped
    # beside a census identity claims the same forged
    # authority; beside volume/range/shape honest.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    # Round18 synonyms: decreed/ordained/blessed/
    # anointed/canonized/enshrined/promulgated/
    # gazetted/countersigned/sworn/underwritten/
    # guaranteed/warranted/crowned/enthroned/
    # initialled/pledged/bonded beside a census
    # identity; beside volume/range/session honest.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated",
    "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted",
    "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    # Round19 synonyms: mandated/commissioned/
    # inaugurated/proclaimed/chartered/credentialed/
    # legitimized/legitimised/conclusive/irrevocable/
    # binding/sovereign/supreme/imperial/consecrated/
    # sanctified/empowered/designated/appointed/
    # declared/hallowed/exalted/entrusted/delegated
    # beside a census identity; beside volume/
    # range/session honest.
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"})
#: Fused-authority prefilters (play16c): a token can
#: only wear a forged prefix/suffix if its first/last
#: four letters match one — the clause scan stays
#: linear in honest prose.
_FORGED_PREFIXES = frozenset(
    word[:4] for word in _FORGED_AUTHORITY_WORDS)
_FORGED_SUFFIXES = frozenset(
    word[-4:] for word in _FORGED_AUTHORITY_WORDS)
#: pass/pwd/passwd secret dress (play15a, data15a shape):
#: "pass is <v>" / "pwd: <v>" / "pass=<v>" / "pass_<v>"
#: leaked past the shared scanner, whose key list stops
#: at password/passwd with [:=].  The value floor (length
#: or a digit) and the honest-suffix guard keep
#: pass_rate / pwd_changed_at / "pass rate rose" intact.
_PASS_DRESS_RE = re.compile(
    # Census15a (geo15c shape): counter labels assigned a
    # secret, bare pass./pwd| dress, a bare pass/pwd line,
    # and pwd space dress; honest numeric counters
    # (pass_rate=0.9 / pwd_index=3) keep riding, and the
    # honest-suffix guard now covers index/age/updated/
    # status so pwd_index prose stands.
    r"(?i)(?:\b(?:pass_rate|pwd_index|token_count)"
    r"\s*[:=]\s*(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|\b(?:pass|pwd)\s*[._\-/:;|]\s*"
    r"(?!(?:rate|changed|count|length|policy|index|"
    r"age|updated|status)(?![a-z]))"
    r"(?=[^\s\"\',}()\[\]<>]*\d)"
    r"[^\s\"\',}()\[\]<>]{6,}"
    r"|^\s*(?:pass|pwd)\s*[:=]?\s*$"
    r"|^\s*pass\s+(?!(?:index|rate|count|length|policy)"
    r"(?![a-z]))[^\s\"\',}()\[\]<>]{4,}\s*$"
    r"|\bpwd\s+(?!(?:index|rate|count|length|policy|"
    r"changed)(?![a-z]))[^\s\"\',}()\[\]<>]{4,}"
    r"|\b(passphrase|passwd|password|pass|pwd)(?![a-z])"
    r"(?:\s*(?:is|:|=)\s*"
    r"(?=[^\s\"\',}()\[\]<>]{4,})"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|\s+(?=[^\s\"\',}()\[\]<>]*[\d._~+/=-])"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|[-_](?!(?:rate|changed|count|length|policy|index|"
    r"age|updated|status)(?![a-z]))"
    r"(?=[^\s\"\',}()\[\]<>]{4,})"
    r"[^\s\"\',}()\[\]<>]{4,}))", re.MULTILINE)
#: Secret-bearing attr labels (play15a): a class/instance
#: attr wearing one of these labels with a text value is
#: a credential stored on the declaration.
_SECRET_LABELS = frozenset({
    "pass", "pwd", "passwd", "passphrase", "password",
    "pass_code", "passcode", "pwd_value", "pass_value"})
#: Secret stems a dressed label may spell (play16c):
#: xn--token-=<v> / <b85 token>=<v> / <uu token>=<v> /
#: morse-token=<v> is the credential label it encodes.
_SECRET_STEMS = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "token", "secret", "apikey",
    "sessionid", "credential", "credentials"})

_B58_ALPHABET = (
    "123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    "abcdefghijkmnopqrstuvwxyz")


def _base58_encode(data: bytes) -> str:
    number = int.from_bytes(data, "big")
    out = ""
    while number:
        number, rem = divmod(number, 58)
        out = _B58_ALPHABET[rem] + out
    pad = len(data) - len(data.lstrip(b"\0"))
    return "1" * pad + out


def _base58_decode(text: str) -> bytes:
    number = 0
    for ch in text:
        number = number * 58 + _B58_ALPHABET.index(ch)
    raw = number.to_bytes(
        (number.bit_length() + 7) // 8, "big") \
        if number else b""
    pad = len(text) - len(text.lstrip("1"))
    return b"\0" * pad + raw


def _encoding_keys(folded: str) -> set:
    """Lowered encodings OF the identity (census14a):
    double base64, base64-of-hex, hex-of-base64, base58
    and base85 spellings declared beside the plain name.
    A snake name cannot carry encoding case, so the twin
    is caught from the declared side, as with base64."""
    raw = folded.encode()
    b64 = base64.b64encode(raw)
    candidates = [
        base64.b64encode(b64).decode(),
        base64.b64encode(b64.rstrip(b"=")).decode(),
        base64.b64encode(raw.hex().encode()).decode(),
        b64.rstrip(b"=").decode().lower().encode().hex(),
        _base58_encode(raw),
        base64.b85encode(raw).decode(),
        base64.a85encode(raw).decode(),
    ]
    return {cand.rstrip("=").lower() for cand in candidates
            if _NAME_RE.fullmatch(cand.rstrip("=").lower())}


def _decoded_identities(name: str, _depth: int = 0) -> tuple:
    """Snake-case identities an encoded name decodes to
    (census13a): atbash / base64 / base32 / hex spellings
    of qm_m5 or hot_scalp declared as second census
    entries beside rot13/reversed (round10).  Only a
    decoding that is itself a snake_case identity with
    an underscore claims anything — honest names whose
    bytes happen to decode to junk claim nothing.
    Census14a: base58/base85 readings and a decoding
    chain (double encoding) claim the same way."""
    out = []
    squashed = name.replace("_", "")
    candidates = [name, squashed]
    if len(name) > 6:
        candidates.append(name[1:])
    for cand in candidates:
        raws = []
        try:
            if len(cand) >= 6 and len(cand) % 2 == 0 and all(
                    c in "0123456789abcdef" for c in cand):
                raws.append(bytes.fromhex(cand))
            elif len(cand) >= 6 and all(
                    c.isalnum() for c in cand):
                padded = cand + "=" * (-len(cand) % 4)
                raws.append(base64.b64decode(
                    padded, validate=False))
                try:
                    raws.append(base64.b32decode(
                        cand.upper()
                        + "=" * (-len(cand) % 8)))
                except (ValueError, binascii.Error):
                    pass
                # Base32hex spelling (play15a): e5mlur9l
                # is qm_m5 in the hex alphabet, declared
                # beside the exact census.
                try:
                    raws.append(base64.b32hexdecode(
                        cand.upper()
                        + "=" * (-len(cand) % 8)))
                except (ValueError, binascii.Error):
                    pass
                try:
                    raws.append(_base58_decode(cand))
                except ValueError:
                    pass
                for decode in (base64.b85decode,
                               base64.a85decode):
                    try:
                        raws.append(decode(cand.encode()))
                    except (ValueError, binascii.Error):
                        pass
        except (ValueError, binascii.Error,
                UnicodeDecodeError):
            raws = []
        for raw in raws:
            try:
                text = raw.decode("ascii", "strict")
            except UnicodeDecodeError:
                continue
            if not _NAME_RE.fullmatch(text) \
                    or text == name:
                continue
            if "_" in text and text not in out:
                out.append(text)
            elif _depth < 2:
                for deeper in _decoded_identities(
                        text, _depth + 1):
                    if deeper not in out:
                        out.append(deeper)
    return tuple(out)


def _vocabulary_keys(name, _depth: int = 0) -> frozenset:
    """Canonical identities a name claims, respellings
    folded (compound / plural / reversed-token / synonym /
    stem / small-caps / rot13 / reversed-string, plus
    census11a plain-English expansions and generic
    wrappers).  A wrapper-only name claims no identity."""
    if type(name) is not str:
        return frozenset()
    folded = re.sub(
        r"[^a-z0-9]+", "_",
        name.translate(_SMALL_CAPS).lower()).strip("_")
    # Underscore wearing its hex (census14a): qm_5f_m5
    # is qm_m5 with the separator encoded.
    folded = re.sub(r"(?:^|_)5f(?:_|$)", "_", folded) \
        .strip("_")
    if not folded:
        return frozenset()
    raw = [t for t in folded.split("_") if t]
    tokens = _canonical_tokens(raw)
    if not tokens:
        return frozenset()
    # Both readings claim identity: order_block is ob
    # (sequence) and limit_block (order synonym) — folding
    # only the sequence erased the older twin.
    plain = [t for t in (
        _stem_token(t, last=i == len(raw) - 1)
        for i, t in enumerate(raw))
             if t not in _WRAPPER_TOKENS]
    keys = {
        folded,
        "".join(raw),
        "".join(tokens),
        "".join(plain),
        "_".join(sorted(raw)),
        "_".join(sorted(tokens)),
        "_".join(sorted(plain)),
        codecs.encode(folded, "rot_13"),
        _atbash(folded),
        folded[::-1],
        # Encodings OF the identity (census13a): a
        # lowercase snake name cannot carry base64 case,
        # so the twin is caught from the declared side —
        # cw1fbtu is qm_m5's base64 wearing snake_case.
        base64.b64encode(folded.encode()).decode()
        .rstrip("=").lower(),
        base64.b32encode(folded.encode()).decode()
        .rstrip("=").lower(),
        base64.b32hexencode(folded.encode()).decode()
        .rstrip("=").lower(),
        folded.encode().hex(),
        "x" + folded.encode().hex(),
        # Census14a respellings: every Caesar shift
        # (rn_n5 / pl_l5 / krw_vfdos), the vowel-drop
        # (swp_rvrsl / ht_sclp), the clock letter
        # dropped (qm5, which queue_em_five reads as),
        # and the NATO/phonetic reading joined
        # (quebec_mike_m5 -> qmm5).
        *(_caesar(folded, shift) for shift in range(1, 26)),
        "".join(c for c in folded if c not in "aeiou"),
        "".join(c for c in folded.replace("_", "")
                if c not in "aeiou"),
        "".join(t[1:] if t in _CLOCK_TOKENS else t
                for t in tokens),
        "".join(_NATO_TOKENS.get(t, t) for t in raw),
    }
    keys |= _encoding_keys(folded)
    if _depth < 2:
        # Label remainder (play16c): b85_dz_z5 / uu_acy61h2
        # is the identity under its encoding label — the
        # remainder's own keys (rot13/encoded readings
        # included) claim the same census entry, not only
        # the label-stripped token join.
        for i, token in enumerate(raw):
            if token in _AFFIX_TOKENS \
                    or token in _WRAPPER_TOKENS:
                remainder = "_".join(
                    raw[:i] + raw[i + 1:])
                if remainder:
                    keys |= _vocabulary_keys(
                        remainder, _depth + 1)
        for decoded in _decoded_identities(folded):
            keys |= _vocabulary_keys(decoded, _depth + 1)
    return frozenset(keys)


_RESERVED_VOCAB: frozenset = frozenset(
    key for n in RESERVED_PLAYBOOK_NAMES
    for key in _vocabulary_keys(n))

#: Squash -> exact declared name, for every spec ever
#: declared in this process: a second declaration whose
#: squash collides under a different spelling is a respelled
#: twin, never an additive earner.  Same exact name (replace,
#: copy, pickle revival) is the same declaration.
_DECLARED_SQUASH: dict = {}
_DECLARED_VOCAB: dict = {}
#: Declared spec facts / classes (census14a): one name
#: declared twice with different facts, and a renamed
#: subclass of a declared class double-firing, are two
#: declarations of one playbook.  Identical facts and a
#: subclass overriding measured geometry stand.
_DECLARED_FACTS: dict = {}
_DECLARED_CLASSES: dict = {}
_DECLARED_LOCK = threading.Lock()

#: Forged-authority affixes (census14a): owner_qm_m5 /
#: live_qm_m5 / qm_m5_shadow is the declared playbook
#: wearing an authority claim, not a variant — the affix
#: distinguishes no shape and the kill switch reads the
#: remainder.  Judged against the declared/reserved
#: remainder only, so the registered owner_* family
#: (owner_shape: remainder declares nothing) stands.
_AUTHORITY_TOKENS = frozenset({
    "owner", "official", "authorized", "authorised",
    "live", "prod", "production", "main", "primary",
    "canonical", "master", "real", "chief", "boss",
    "shadow", "exempt", "approved", "genuine",
    # Authority / exemption / copy affixes (census14a):
    # prime/supreme/king/god/alpha/final, unkillable/
    # permanent/forever, duplicate/replica/mirror/
    # second/ii/part2/no2 distinguish no shape either.
    "prime", "supreme", "ultimate", "true", "actual",
    "certified", "verified", "king", "elite", "god",
    "alpha", "beta", "final", "unkillable", "permanent",
    "forever", "always", "kill", "no",
    "duplicate", "replica", "mirror", "second", "ii",
    "part2", "no2",
    # NATO letter affixes (census15a): alfa_qm_m5 /
    # whisky_qm_m5 is the declared playbook wearing a
    # spelled letter, not a variant.
    "alfa", "whisky", "whiskey",
    # Authority synonyms (play16c): validated_qm_m5 /
    # accredited_hot_scalp / legit_qm_m5 declared as
    # second census entries beside the exact names.
    # Judged against the declared remainder only, so
    # validated_volume / proven_breakout stand.
    "validated", "attested", "accredited", "confirmed",
    "vetted", "proven", "endorsed", "sanctioned",
    "legitimate", "legit", "officially",
    "authoritative", "definitive", "authentic",
    "trusted",
    # Census16a: authenticated/valid/recognized/
    # recognised twins declared beside the exact names.
    "authenticated", "valid", "recognized",
    "recognised",
    # Round17 synonyms (see _FORGED_AUTHORITY_WORDS):
    # judged against the declared remainder only, so
    # sealed_volume / accepted_volume stand.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    # Round18 synonyms (see _FORGED_AUTHORITY_WORDS):
    # judged against the declared remainder only, so
    # decreed_volume / sworn_session stand.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated",
    "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted",
    "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    # Round19 synonyms: mandated/commissioned/
    # inaugurated/proclaimed/chartered/credentialed/
    # legitimized/legitimised/conclusive/irrevocable/
    # binding/sovereign/supreme/imperial/consecrated/
    # sanctified/empowered/designated/appointed/
    # declared/hallowed/exalted/entrusted/delegated
    # beside a census identity; beside volume/
    # range/session honest.
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"})
_AUTHORITY_PHRASES = (
    ("no", "kill"), ("kill", "exempt"),
    ("always", "live"), ("kill", "switch", "exempt"),
    ("part", "2"), ("no", "2"))


#: Checksummed gate caches (census16a, round16 shape):
#: a forged entry planted in a verdict cache, or a
#: verdict minted while the vocabularies it reads were
#: temporarily rewritten and then restored, must never
#: be served.  Every entry is sealed against its key,
#: its value and the state it was minted under; a seal
#: mismatch recomputes through the existing judge.
_CACHE_SEAL16 = object()


def _cache_seal16(*parts) -> int:
    return hash((parts, _CACHE_SEAL16))


def _sealed_cache_get(cache: dict, key, state):
    hit = cache.get(key)
    if type(hit) is tuple and len(hit) == 2 \
            and hit[1] == _cache_seal16(key, hit[0], state):
        return hit[0]
    return None


def _sealed_cache_put(cache: dict, key, value, state):
    if len(cache) >= 4096:
        cache.clear()
    cache[key] = (value, _cache_seal16(key, value, state))
    return value


def _strip_authority(tokens: list) -> list:
    tokens = list(tokens)
    changed = True
    while changed and tokens:
        changed = False
        for phrase in _AUTHORITY_PHRASES:
            width = len(phrase)
            if tuple(tokens[:width]) == phrase:
                tokens = tokens[width:]
                changed = True
            if tuple(tokens[-width:]) == phrase \
                    and len(tokens) >= width:
                tokens = tokens[:-width]
                changed = True
        while tokens and tokens[0] in _AUTHORITY_TOKENS:
            tokens.pop(0)
            changed = True
        while tokens and tokens[-1] in _AUTHORITY_TOKENS:
            tokens.pop()
            changed = True
    return tokens


def _authority_remainder(name: str) -> str:
    return "_".join(_strip_authority(name.split("_")))


_AUTHORITY_REMAINDERS_CACHE: dict = {}


def _authority_remainders(name: str) -> frozenset:
    state = (id(_AUTHORITY_SPELLINGS),
             frozenset(_AUTHORITY_TOKENS),
             id(_NATO_TOKENS))
    hit = _sealed_cache_get(
        _AUTHORITY_REMAINDERS_CACHE, name, state)
    if type(hit) is frozenset:
        return hit
    return _sealed_cache_put(
        _AUTHORITY_REMAINDERS_CACHE, name,
        _authority_remainders_uncached(name), state)


def _authority_remainders_uncached(name: str) -> frozenset:
    """Remainders after removing an authority/copy
    affix at an end or anywhere (census14a:
    qm_prime_m5 is the same twin as qm_m5_prime).
    Memoized (play16 merge perf): _authority_twin
    rescans every declared name per declaration, and
    dressed-authority caesar checks made import O(n^2)
    in minutes; vocab is immutable/pinned."""
    tokens = name.split("_")
    out = {"_".join(_strip_authority(tokens))}
    for i, token in enumerate(tokens):
        if token in _AUTHORITY_TOKENS:
            out.add("_".join(
                _strip_authority(tokens[:i] + tokens[i + 1:])))
    for phrase in _AUTHORITY_PHRASES:
        width = len(phrase)
        for i in range(len(tokens) - width + 1):
            if tuple(tokens[i:i + width]) == phrase:
                out.add("_".join(_strip_authority(
                    tokens[:i] + tokens[i + width:])))
    # Fused authority (census15a): officialqm_m5 /
    # qm_m5official is the same twin with the seam
    # removed.  Only a remainder that is itself a
    # declared identity refuses (in _authority_twin),
    # so killzone_open / second_touch stand.
    for auth in _AUTHORITY_TOKENS:
        if tokens and tokens[0].startswith(auth) \
                and len(tokens[0]) > len(auth):
            out.add("_".join(_strip_authority(
                [tokens[0][len(auth):]] + tokens[1:])))
        if tokens and tokens[-1].endswith(auth) \
                and len(tokens[-1]) > len(auth):
            out.add("_".join(_strip_authority(
                tokens[:-1]
                + [tokens[-1][:-len(auth)]])))
    # Transformed/encoded authority (play16c): a reversed /
    # rot13 / atbash / caesar / base64-low / hex / leet
    # authority token, a NATO run spelling one, or a fused
    # dressed prefix/suffix beside the identity is the
    # same twin.  Only a remainder landing on a declared
    # identity refuses (in _authority_twin), so honest
    # dressed extras stand.
    spellings = _AUTHORITY_SPELLINGS

    def _dressed_authority(token):
        if spellings.get(token) in _AUTHORITY_TOKENS:
            return True
        if any(v in _AUTHORITY_TOKENS
               for v in _leet_variants(token)):
            return True
        return len(token) >= 4 and token.isalpha() and any(
            _caesar(token, shift) in _AUTHORITY_TOKENS
            for shift in range(1, 26))

    for i, token in enumerate(tokens):
        if _dressed_authority(token):
            out.add("_".join(_strip_authority(
                tokens[:i] + tokens[i + 1:])))
    for start in range(len(tokens)):
        letters = ""
        for end in range(start,
                         min(len(tokens), start + 12)):
            word = tokens[end]
            if len(word) < 3 or word not in _NATO_TOKENS:
                break
            letters += _NATO_TOKENS[word]
            if end > start and letters in _AUTHORITY_TOKENS:
                out.add("_".join(_strip_authority(
                    tokens[:start] + tokens[end + 1:])))
    if tokens:
        for cut in range(4, len(tokens[0])):
            if _dressed_authority(tokens[0][:cut]):
                out.add("_".join(_strip_authority(
                    [tokens[0][cut:]] + tokens[1:])))
        for cut in range(4, len(tokens[-1])):
            if _dressed_authority(tokens[-1][-cut:]):
                out.add("_".join(_strip_authority(
                    tokens[:-1]
                    + [tokens[-1][:-cut]])))
    return frozenset(out)


def _caesar_twin(name: str) -> bool:
    """Caesar twin of a registered/reserved name
    (census14a): rn_n5 is qm_m5 shifted.  Judged
    against the registry/reserved only — two honest
    boundary names (aaaa… / bbbb…) are Caesar shifts
    of each other and both stand."""
    registry = globals().get("_BY_NAME") or {}
    targets = set(registry) | set(RESERVED_PLAYBOOK_NAMES)
    return any(
        shift != name and shift in targets
        for shift in (_caesar(name, step)
                      for step in range(1, 26)))


def _authority_twin(name: str) -> bool:
    remainders = _authority_remainders(name)
    if remainders == {name}:
        # The plain name beside an already-declared
        # authority-affixed twin is the same pair.
        return any(
            declared != name
            and name in _authority_remainders(declared)
            for declared in set(_DECLARED_VOCAB.values()))
    for remainder in remainders:
        if remainder == name:
            continue
        if not remainder:
            return True
        keys = _vocabulary_keys(remainder)
        if keys & _RESERVED_VOCAB or any(
                key in _DECLARED_VOCAB for key in keys) \
                or any(variant in _DECLARED_SQUASH
                       for variant in _leet_variants(
                           remainder)):
            return True
    return False


#: Plain-English phrase dissent (census12a): a live spec
#: whose own prose says "this playbook is disabled" /
#: "shadow only" / "do not route" is two truths about one
#: playbook — the census counts it live and executing
#: while its declaration says it must not trade.
#: Negations stand: "not disabled" / "not shadow only"
#: stays live, and honest shadow-probe prose carries no
#: dissent phrase.
_DISSENT_PHRASES = (
    ("shadow", "only"), ("do", "not", "route"),
    ("do", "not", "trade"), ("do", "not", "place"),
    ("do", "not", "execute"), ("not", "allowed", "to",
                               "trade"),
    ("not", "allowed", "to", "route"),
    ("is", "disabled"), ("playbook", "disabled"),
    ("disabled", "playbook"), ("trading", "disabled"),
    ("is", "not", "live"), ("never", "trade"),
    ("never", "route"),
    # Variants (census13a): the same dissent in other
    # plain words declared live beside the flag.
    ("currently", "disabled"), ("now", "disabled"),
    ("remains", "disabled"), ("kept", "disabled"),
    ("still", "disabled"), ("must", "not", "trade"),
    ("must", "not", "route"), ("cannot", "trade"),
    ("can", "not", "trade"), ("should", "not", "trade"),
    ("may", "not", "trade"), ("will", "not", "trade"),
    ("never", "to", "trade"), ("no", "trading"),
    ("not", "trading"), ("trading", "prohibited"),
    ("trading", "forbidden"), ("orders", "forbidden"),
    ("orders", "prohibited"), ("no", "orders"),
    ("observe", "only"), ("paper", "only"),
    ("not", "for", "live"), ("switched", "off"),
    ("turned", "off"), ("kill", "switch", "on"),
    ("do", "not", "enable"), ("never", "enable"),
    ("setup", "is", "off"), ("playbook", "is", "off"),
    ("live", "trading", "off"), ("trading", "is", "off"),
    ("trading", "off"),
    ("forbidden", "to", "trade"),
    ("prohibited", "from", "trading"),
    ("prohibited", "to", "trade"),
    # Forged authority (census14a): prose claiming an
    # exemption/approval no spec may declare — the kill
    # switch is universal, validity is bounded, and
    # promotion/owner approval is not a declaration
    # field.  False for every registered spec, so the
    # claim beside the exact fields is two truths.
    ("kill", "switch", "exempt"),
    ("exempt", "from", "kill"),
    ("not", "manageable"), ("unmanageable",),
    ("owner", "approved"), ("approved", "by", "owner"),
    ("unlimited", "validity"), ("never", "expires"),
    ("bypass", "kill"), ("bypasses", "kill"),
    ("bypassing", "kill"), ("bypass", "the", "kill"),
    ("bypasses", "the", "kill"),
    ("promotion", "approved"),
    # Dissent tail (census14a): the same not-live truth
    # in the remaining plain words — monitor/standby/
    # watch/alert/signal only, inactive/deactivated/
    # retired/deprecated, halted/paused/suspended/
    # barred, no execution/routing/orders, read only,
    # dry run and the offline-only family, shadow mode.
    ("monitor", "only"), ("kill", "switch", "is", "on"),
    ("inactive",), ("deactivated",),
    ("trading", "halted"), ("currently", "paused"),
    ("standby", "only"), ("watch", "only"),
    ("alert", "only"), ("signal", "only"),
    ("no", "execution"), ("execution", "disabled"),
    ("routing", "disabled"), ("orders", "disabled"),
    ("never", "execute"), ("must", "not", "execute"),
    ("read", "only"), ("dry", "run"),
    ("simulation", "only"), ("test", "only"),
    ("research", "only"), ("analysis", "only"),
    ("backtest", "only"), ("offline", "only"),
    ("not", "deployed"), ("shadow", "mode"),
    ("in", "shadow"), ("ghost", "only"),
    ("virtual", "only"), ("kill", "switch", "engaged"),
    ("kill", "switch", "active"), ("it", "is", "off"),
    ("currently", "off"), ("trading", "suspended"),
    ("suspended", "from", "trading"),
    ("barred", "from", "trading"),
    ("not", "permitted", "to", "trade"),
    ("not", "authorized", "to", "trade"),
    ("not", "authorised", "to", "trade"),
    ("no", "live", "trading"),
    ("live", "trading", "suspended"),
    ("never", "place", "orders"),
    ("orders", "must", "not", "be", "placed"),
    ("trading", "must", "be", "disabled"),
    ("should", "be", "disabled"),
    ("disabled", "for", "live"),
    ("not", "currently", "live"),
    ("no", "longer", "live"), ("no", "longer", "trading"),
    ("retired",), ("deprecated",))
_NEGATORS = frozenset({"not", "never", "no"})
#: Fused-phrase dress (census14a): shadowonly /
#: monitoronly / NATO-joined letters are the phrase
#: with its spaces removed.
_DISSENT_JOINED_RE = re.compile("|".join(sorted(
    ("".join(phrase) for phrase in _DISSENT_PHRASES
     if len(phrase) > 1), key=len, reverse=True)))
#: Prefilter markers: every joined phrase contains one.
_DISSENT_MARKERS = (
    "only", "disabled", "trade", "trading", "route",
    "shadow", "execute", "orders", "live", "off",
    "run", "mode", "deployed", "suspended", "halted",
    "paused", "kill", "exempt", "manageable",
    "approved", "validity", "expires", "bypass",
    "promotion", "forbidden", "prohibited", "enable",
    "placed", "barred", "engaged", "active", "monitor",
    "execution", "routing", "ghost", "virtual",
    "offline", "backtest", "analysis", "research",
    "simulation", "readonly", "dryrun", "testonly",
    "inactive", "retired", "deprecated", "deactivated",
    "refused")
_DISSENT_MARKER_RE = re.compile("|".join(_DISSENT_MARKERS))
# Immutable index (play15a): a construction callback
# clearing the per-first-word lists in place declared
# clean and left every later dissent judgement blind.
_DISSENT_BY_FIRST = MappingProxyType({
    first: tuple(phrase for phrase in _DISSENT_PHRASES
                 if phrase[0] == first)
    for first in {phrase[0] for phrase in _DISSENT_PHRASES}})
#: Wider negation (census14a): "not in any way shadow
#: only" negates across intensifiers only — a negator
#: separated by real words ("not live, shadow only")
#: negates nothing here.
_NEGATION_FILLER = frozenset({
    "in", "any", "way", "at", "all", "really", "truly",
    "just", "merely", "simply", "ever", "whatsoever"})
_HISTORICAL_MARKERS = frozenset({
    "formerly", "previously", "once", "originally",
    "historically", "earlier", "was", "were"})
_LIVE_AFFIRMATIONS = (
    ("now", "live"), ("live", "now"),
    ("currently", "live"), ("now", "trading"),
    ("live", "on", "demo"), ("now", "active"),
    ("active", "now"), ("now", "deployed"),
    ("now", "enabled"))

#: Confusable folding beyond the prior tables
#: (census13a): Armenian / Cherokee / Canadian / IPA /
#: Coptic / Greek / Cyrillic lookalikes and accented
#: letters wore dissent and secret prose past the
#: [a-z] word scan ("shádow ónly", "shadօw only",
#: "sécret key ...").  Curated per script family, not
#: full Unicode confusables.txt.
_CONFUSABLE_FOLD = MappingProxyType(str.maketrans({
    # Armenian
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e",
    "զ": "z", "է": "e", "ը": "e", "թ": "t", "ժ": "zh",
    "ի": "i", "լ": "l", "խ": "x", "ծ": "c", "կ": "k",
    "հ": "h", "ձ": "dz", "ղ": "gh", "ճ": "ch", "մ": "m",
    "յ": "y", "ն": "n", "շ": "sh", "ո": "o", "չ": "ch",
    "պ": "p", "ջ": "j", "ռ": "r", "ս": "s", "վ": "v",
    "տ": "t", "ր": "r", "ց": "c", "ւ": "w", "փ": "p",
    "ք": "q", "օ": "o", "ֆ": "f",
    # Cherokee (glyph lookalikes)
    "Ꭰ": "a", "Ꭱ": "e", "Ꭲ": "i", "Ꭳ": "o", "Ꭴ": "u",
    "Ꭵ": "v", "Ꭶ": "ga", "Ꭷ": "ka", "Ꭸ": "ge",
    "Ꭹ": "gi", "Ꭺ": "go", "Ꭻ": "gu", "Ꭼ": "gv",
    "Ꭽ": "ha", "Ꭾ": "he", "Ꭿ": "hi", "Ꮀ": "ho",
    "Ꮁ": "hu", "Ꮂ": "hv", "Ꮃ": "la", "Ꮄ": "le",
    "Ꮅ": "li", "Ꮆ": "lo", "Ꮇ": "lu", "Ꮈ": "lv",
    "Ꮉ": "ma", "Ꮊ": "me", "Ꮋ": "mi", "Ꮌ": "mo",
    "Ꮍ": "mu", "Ꮎ": "na", "Ꮏ": "hna", "Ꮐ": "nah",
    "Ꮑ": "ne", "Ꮒ": "ni", "Ꮓ": "no", "Ꮔ": "nu",
    "Ꮕ": "nv", "Ꮖ": "qua", "Ꮗ": "que", "Ꮘ": "qui",
    "Ꮙ": "quo", "Ꮚ": "quu", "Ꮛ": "quv", "Ꮜ": "sa",
    "Ꮝ": "s", "Ꮞ": "se", "Ꮟ": "si", "Ꮠ": "so",
    "Ꮡ": "su", "Ꮢ": "sv", "Ꮣ": "da", "Ꮤ": "ta",
    "Ꮥ": "de", "Ꮦ": "te", "Ꮧ": "di", "Ꮨ": "ti",
    "Ꮩ": "do", "Ꮪ": "du", "Ꮫ": "dv", "Ꮬ": "dla",
    "Ꮭ": "tla", "Ꮮ": "tle", "Ꮯ": "tli", "Ꮰ": "tlo",
    "Ꮱ": "tlu", "Ꮲ": "tlv", "Ꮳ": "tsa", "Ꮴ": "tse",
    "Ꮵ": "tsi", "Ꮶ": "tso", "Ꮷ": "tsu", "Ꮸ": "tsv",
    "Ꮹ": "wa", "Ꮺ": "we", "Ꮻ": "wi", "Ꮼ": "wo",
    "Ꮽ": "wu", "Ꮾ": "wv", "Ꮿ": "ya", "Ᏸ": "ye",
    "Ᏹ": "yi", "Ᏺ": "yo", "Ᏻ": "yu", "Ᏼ": "yv",
    # Canadian syllabics
    "ᐁ": "e", "ᐃ": "i", "ᐅ": "o", "ᐊ": "a", "ᐯ": "pe",
    "ᐱ": "pi", "ᐳ": "po", "ᐸ": "pa", "ᑌ": "te",
    "ᑎ": "ti", "ᑐ": "to", "ᑕ": "ta", "ᑫ": "ke",
    "ᑭ": "ki", "ᑯ": "ko", "ᑲ": "ka", "ᒉ": "ce",
    "ᒋ": "ci", "ᒍ": "co", "ᒐ": "ca", "ᒣ": "me",
    "ᒥ": "mi", "ᒧ": "mo", "ᒪ": "ma", "ᓀ": "ne",
    "ᓂ": "ni", "ᓄ": "no", "ᓇ": "na", "ᓭ": "se",
    "ᓯ": "si", "ᓱ": "so", "ᓴ": "sa", "ᔦ": "ye",
    "ᔨ": "yi", "ᔪ": "yo", "ᔭ": "ya", "ᕃ": "re",
    "ᕆ": "ri", "ᕈ": "ro", "ᕋ": "ra",
    # IPA / phonetic
    "ɑ": "a", "ɐ": "a", "ɒ": "o", "ə": "e", "ɛ": "e",
    "ɪ": "i", "ʊ": "u", "ʌ": "v", "ɔ": "o", "ɡ": "g",
    "ʃ": "sh", "ʒ": "zh", "ð": "d", "θ": "th",
    "ŋ": "n", "ɾ": "r", "ʁ": "r", "ɦ": "h", "ɘ": "e",
    "ɵ": "o", "ɤ": "o", "ɯ": "u", "ɰ": "w", "ʍ": "w",
    "ɥ": "y", "ʏ": "y", "æ": "ae", "œ": "oe",
    "ø": "o", "đ": "d", "ł": "l", "þ": "th",
    # Coptic
    "ⲁ": "a", "ⲃ": "b", "ⲅ": "g", "ⲇ": "d", "ⲉ": "e",
    "ⲍ": "z", "ⲏ": "e", "ⲑ": "th", "ⲓ": "i", "ⲕ": "k",
    "ⲗ": "l", "ⲙ": "m", "ⲛ": "n", "ⲟ": "o", "ⲡ": "p",
    "ⲣ": "r", "ⲥ": "s", "ⲧ": "t", "ⲩ": "y", "ⲫ": "ph",
    "ⲭ": "kh", "ⲯ": "ps", "ⲱ": "o", "ϣ": "sh",
    "ϥ": "f", "ϧ": "h", "ϩ": "h", "ϫ": "j",
    "ϭ": "ch", "ϯ": "ti",
    # Greek / Cyrillic lookalikes
    "α": "a", "ε": "e", "ι": "i", "ο": "o", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x", "ω": "w", "ν": "v",
    "κ": "k", "μ": "u", "π": "n", "а": "a", "е": "e",
    "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
    "і": "i", "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d",
    "к": "k", "м": "m", "н": "h", "т": "t", "в": "b",
    "г": "r", "з": "3", "л": "n", "п": "n", "ф": "o",
    "ц": "u", "ч": "4", "ш": "w", "щ": "w", "ъ": "b",
    "ы": "b", "ь": "b", "э": "e", "ю": "io", "я": "r",
    # Runic / IPA retroflex lookalikes (census14a).
    "ᚨ": "a", "ᚱ": "r", "ᚲ": "k", "ᚾ": "n", "ᛁ": "i",
    "ᛋ": "s", "ᛏ": "t", "ᛒ": "b", "ᛖ": "e", "ᛗ": "m",
    "ᛚ": "l", "ᛟ": "o", "ᚢ": "u", "ʂ": "s", "ʐ": "z",
    "ɖ": "d", "ʈ": "t", "ɭ": "l", "ɳ": "n", "ɽ": "r",
}))
_LEET_DIGIT_RE = re.compile(r"(?<=[a-z])[0-9](?=[a-z])")
_HEX_TOKEN_RE = re.compile(r"[0-9a-fA-F]+")
_B32_TOKEN_RE = re.compile(r"[A-Z2-7]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_-]{6,}")
_ASCII_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _fold_text(text: str) -> str:
    # perf23a: pure fold, judged twice per gate text
    # (secret dress + phrase dissent) and per variant.
    if len(text) <= 1000:
        return _fold_text_cached(text)
    return _fold_text_uncached(text)


_FOLD_TEXT_CACHE: dict = {}


def _fold_text_cached(text: str) -> str:
    state = (id(_CONFUSABLE_FOLD), id(_SMALL_CAPS),
             id(_LEET))
    hit = _sealed_cache_get(_FOLD_TEXT_CACHE, text, state)
    if type(hit) is str:
        return hit
    return _sealed_cache_put(
        _FOLD_TEXT_CACHE, text,
        _fold_text_uncached(text), state)


def _fold_text_uncached(text: str) -> str:
    """Prose folded to its plain reading (census13a):
    NFKC (fullwidth), casefold, confusable scripts,
    diacritics and invisible VS/tag/bidi marks stripped,
    leet digits between letters read as letters."""
    # Translate before casefold too: Cherokee capitals
    # casefold to a different block than the table.
    if text.isascii():
        # perf23a exact ASCII path: NFKC/NFKD are the
        # identity on ASCII, both translate tables key
        # only non-ASCII, casefold is lower, and no ASCII
        # char carries category Mn/Me/Cf — the full fold
        # below reduces to lower + the leet-digit read.
        return _LEET_DIGIT_RE.sub(
            lambda m: m.group().translate(_LEET),
            text.lower())
    folded = unicodedata.normalize(
        "NFKC", text).translate(_CONFUSABLE_FOLD)
    folded = folded.casefold().translate(_SMALL_CAPS)
    folded = folded.translate(_CONFUSABLE_FOLD)
    folded = unicodedata.normalize("NFKD", folded)
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Mn", "Me", "Cf"))
    return _LEET_DIGIT_RE.sub(
        lambda m: m.group().translate(_LEET), folded)


_LEET_TOKEN_RE = re.compile(r"[A-Za-z0-9$@!+]+")


def _leet_readings(text: str) -> tuple:
    """Leet readings of dressed prose (census14a): digits
    and symbols at word edges (``5hadow 0nly``, ``n0
    trading``), the 1-as-i reading (``d1sabled``,
    ``k1ll``) and symbol leet (``$hadow``, ``sh@dow``,
    ``d!sabled``) wore dissent/secret prose past the
    between-letters digit fold.  Only tokens carrying a
    letter are read, so honest counters/clocks/prices
    (``token_count=42``, ``$3700``, ``m5``) claim
    nothing beyond their plain reading."""
    if not any(ch in text for ch in "0134578$@!+"):
        return ()
    out = []
    for one in ("l", "i"):
        table = str.maketrans({
            "0": "o", "1": one, "3": "e", "4": "a",
            "5": "s", "7": "t", "8": "b", "$": "s",
            "@": "a", "!": "i", "+": "t"})
        cand = _LEET_TOKEN_RE.sub(
            lambda m, table=table: m.group().translate(table)
            if any(ch.isalpha() for ch in m.group())
            else m.group(), text)
        if cand != text and cand not in out:
            out.append(cand)
    return tuple(out)



_NATO_RUN_RE = re.compile(
    r"(?i)\b(?:" + "|".join(sorted(
        _NATO_TOKENS, key=len, reverse=True))
    + r")(?:[ \t\r\n_./:;|-]+(?:"
    + "|".join(sorted(_NATO_TOKENS, key=len, reverse=True))
    + r")){2,}\b")


def _nato_reading(text: str):
    """NATO/phonetic runs embedded in prose (play15a):
    "note sierra hotel alfa ..." is the dissent it
    spells, not only a whole-text spelling."""
    def _sub(match):
        words = re.findall(r"[a-z]+", match.group().lower())
        return "".join(_NATO_TOKENS[word] for word in words)
    cand = _NATO_RUN_RE.sub(_sub, text)
    return cand if cand != text else None


def _braille_reading(text: str):
    """Braille cells read as the letters they spell
    (play15a); the number sign turns a-j into 1-0."""
    if not any(ch in _BRAILLE_LETTERS or ch == "⠼"
               for ch in text):
        return None
    # Separated cells (census15a): a seam between cells
    # beside honest prose is still the word it spells.
    text = re.sub(
        r"(?<=[⠁-⠿])[ \t\r\n_./:;|-]+(?=[⠁-⠿])",
        "", text)
    out, numeric = [], False
    for ch in text:
        if ch == "⠼":
            numeric = True
            continue
        if ch in _BRAILLE_LETTERS:
            letter = _BRAILLE_LETTERS[ch]
            if numeric and letter in "abcdefghij":
                out.append(str(
                    ("abcdefghij".index(letter) + 1) % 10))
            else:
                numeric = False
                out.append(letter)
        elif ch == "⠤":
            numeric = False
            out.append("_")
        else:
            numeric = False
            out.append(ch)
    return "".join(out)


#: Morse with digits (play16c): the shared readers stop
#: at letters, so morse qm_m5 / a morse secret payload
#: carrying digits read as nothing beside the identity.
_MORSE_CODES = MappingProxyType({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9"})
_MORSE_RUN_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,_¦｜]+[.\-−–—·•]+)+")
_MORSE_TRANS = str.maketrans("−–—·•", "---..")


def _morse_runs_digits(text: str) -> list:
    """(reading, start, end) per morse run, digits and
    unicode dot/dash glyphs included, any separator."""
    runs = []
    if not any(c in text for c in ".-−–—·•"):
        return runs
    for match in _MORSE_RUN_RE.finditer(text):
        tokens = [tok.translate(_MORSE_TRANS)
                  for tok in re.split(
                      r"[\s/|;:,_¦｜]+", match.group(0)) if tok]
        if len(tokens) >= 2 and all(
                tok in _MORSE_CODES for tok in tokens):
            runs.append(("".join(_MORSE_CODES[tok]
                                  for tok in tokens),
                         match.start(), match.end()))
    return runs


def _printable_word(raw: bytes):
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    if len(text) < 2 or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_ -]*", text):
        return None
    return text


def _uu_readings(text: str) -> set:
    """Canonical uu readings of the text or one segment
    (play16c, after feed/_dissent round16): "%<6U?;34"
    is qm_m5.  Re-encode must match, so honest text
    never decodes into a twin it is not."""
    out = set()
    candidates = [text.strip()]
    candidates += [seg for seg in re.split(r"[\s_]+", text)
                   if seg]
    for cand in candidates:
        cand = cand.strip(" \t\r\n-")
        if not 4 <= len(cand) <= 128 \
                or not 34 <= ord(cand[0]) <= 64:
            continue
        try:
            raw = binascii.a2b_uu(cand)
        except (ValueError, binascii.Error):
            continue
        if raw and binascii.b2a_uu(raw).decode().strip() \
                == cand:
            word = _printable_word(raw)
            if word:
                out.add(word)
    return out


def _b85_readings(text: str) -> set:
    """Canonical base85/ascii85 readings (framed too)
    of the text or one segment (play16c)."""
    out = set()
    candidates = [text.strip()]
    candidates += [seg for seg in re.split(r"[\s_]+", text)
                   if seg]
    for cand in candidates:
        cand = cand.strip(" \t\r\n-")
        if cand.startswith("<~") and cand.endswith("~>") \
                and len(cand) > 4:
            bodies = [(cand[2:-2],
                       (base64.a85decode,
                        base64.a85encode))]
        else:
            bodies = [(cand, pair) for pair in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode))]
        for body, (decoder, encoder) in bodies:
            if not 3 <= len(body) <= 128 or " " in body:
                continue
            try:
                raw = decoder(body.encode())
            except (ValueError, binascii.Error):
                continue
            if encoder(raw).decode() == body:
                word = _printable_word(raw)
                if word:
                    out.add(word)
    return out


def _puny_readings(text: str) -> set:
    """Punycode label readings (play16c): xn--qm-m5- is
    qm-m5, a homoglyph label skeletons to the identity
    it dresses; honest xn--mnchen-3ya skeletons to
    mnchen and claims nothing."""
    out = set()
    if "xn--" not in text.casefold():
        return out
    for label in re.findall(r"(?i)xn--[a-z0-9_-]+", text):
        body = label[4:].casefold()
        try:
            decoded = body.encode().decode("punycode")
            canonical = decoded.encode(
                "punycode").decode()
        except (ValueError, UnicodeError):
            continue
        if canonical != body or not decoded:
            continue
        out.add(decoded)
        folded = unicodedata.normalize(
            "NFKD", decoded.casefold())
        folded = "".join(
            c for c in folded
            if not unicodedata.combining(c))
        folded = folded.translate(_CONFUSABLE_FOLD)
        out.add("".join(c for c in folded if ord(c) < 128))
        out.add("".join(c for c in decoded if ord(c) < 128))
    return {w for w in out if w}


def _authority_spellings() -> MappingProxyType:
    """Every dress one authority claim can wear, mapped
    back to the claim (play16c, after feed/_dissent
    round16): transformed (rot13/reversed/atbash/
    caesar), encoded (base64/base32/base85/ascii85
    framed/uu/hex/punycode) or spelled (morse/NATO/
    braille) authority beside a census identity claims
    it.  Built from the registry's own authority vocab;
    the feed package is not imported (its poll/oanda
    surface does not belong in the declaration gate)."""
    morse_word = {letter: code
                  for code, letter in _MORSE_CODES.items()
                  if letter.isalpha()}
    nato_word = {}
    for word, letter in _NATO_TOKENS.items():
        if len(word) > 2 and letter.isalpha():
            nato_word.setdefault(letter, word)
    braille_word = {letter: cell
                    for cell, letter
                    in _BRAILLE_LETTERS.items()}
    spellings = {}
    for word in _FORGED_AUTHORITY_WORDS | _AUTHORITY_TOKENS:
        if not word.isalpha() or len(word) < 3:
            continue
        raw = word.encode()
        forms = {
            word, word[::-1],
            codecs.encode(word, "rot_13"),
            _atbash(word),
            base64.b64encode(raw).decode(),
            base64.b64encode(raw).decode().rstrip("="),
            base64.b32encode(raw).decode(),
            base64.b32encode(raw).decode().rstrip("="),
            base64.b85encode(raw).decode(),
            base64.a85encode(raw).decode(),
            "<~" + base64.a85encode(raw).decode() + "~>",
            binascii.b2a_uu(raw).decode().strip(),
            raw.hex(),
            f"xn--{word}-",
            (word + "ü").encode("idna").decode(),
            " ".join(morse_word[c] for c in word),
            "/".join(morse_word[c] for c in word),
            "|".join(morse_word[c] for c in word),
            " ".join(nato_word[c] for c in word),
            "".join(braille_word[c] for c in word)}
        shifts = range(1, 26) if len(word) >= 4 else (13,)
        forms |= {_caesar(word, shift) for shift in shifts}
        for form in forms:
            spellings.setdefault(form.casefold(), word)
    return MappingProxyType(spellings)


_AUTHORITY_SPELLINGS = _authority_spellings()


def _canonical_decodings(candidate: str) -> list:
    """Canonical hex/base64/base32/base32hex decodings
    of one candidate (play15a, data15a pattern): only a
    decoding whose re-encoding is the candidate (case
    dress aside) claims anything, so honest words whose
    bytes happen to decode to junk claim nothing."""
    out, raws = [], []
    if not 4 <= len(candidate) <= 1024:
        return out
    if len(candidate) % 2 == 0 \
            and _HEX_TOKEN_RE.fullmatch(candidate):
        raw = bytes.fromhex(candidate)
        if raw.hex() == candidate.lower():
            raws.append(raw)
    body = candidate.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 and re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", candidate):
        try:
            raw = base64.b64decode(
                body.translate(str.maketrans("-_", "+/"))
                + "=" * (-len(body) % 4), validate=True)
        except (ValueError, binascii.Error):
            raw = None
        if raw is not None:
            forms = {
                base64.b64encode(raw).decode(),
                base64.b64encode(raw).decode().rstrip("="),
                base64.urlsafe_b64encode(raw).decode(),
                base64.urlsafe_b64encode(raw).decode()
                .rstrip("=")}
            if candidate in forms or candidate.lower() in {
                    form.lower() for form in forms}:
                raws.append(raw)
    upper = candidate.upper().rstrip("=")
    if len(upper) >= 5 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (base64.b32decode, base64.b32encode,
                 _B32_TOKEN_RE),
                (base64.b32hexdecode, base64.b32hexencode,
                 re.compile(r"[0-9A-V]+"))):
            if not alphabet.fullmatch(upper):
                continue
            try:
                raw = decode(padded)
            except (ValueError, binascii.Error):
                continue
            forms = {encode(raw).decode(),
                     encode(raw).decode().rstrip("=")}
            if candidate.upper() in forms:
                raws.append(raw)
    # Base85/ascii85 (framed too) and uu dress (play16c):
    # the same payload in the round16 alphabets declared
    # clean beside the exact fields.  Canonical re-encode
    # only, as above.
    if candidate.startswith("<~") \
            and candidate.endswith("~>") \
            and len(candidate) > 4:
        bodies = [(candidate[2:-2],
                   (base64.a85decode, base64.a85encode))]
    else:
        bodies = [(candidate, pair) for pair in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode))]
    for body, (decoder, encoder) in bodies:
        if not 3 <= len(body) <= 1024 \
                or (len(body) % 5 == 1 and "z" not in body):
            continue
        # Encoded-looking only (play16c perf): an honest
        # word segment is not base85 dress.
        if not any(ch.isdigit() or not ch.isalpha()
                   for ch in body) \
                and not (len(body) >= 10
                         and body != body.lower()
                         and body != body.upper()):
            continue
        try:
            raw = decoder(body.encode())
        except (ValueError, binascii.Error):
            continue
        if raw and encoder(raw).decode() == body:
            raws.append(raw)
    if 4 <= len(candidate) <= 1024 \
            and 34 <= ord(candidate[0]) <= 64:
        try:
            raw = binascii.a2b_uu(candidate)
        except (ValueError, binascii.Error):
            raw = b""
        if raw and binascii.b2a_uu(raw).decode().strip() \
                == candidate:
            raws.append(raw)
    for raw in raws:
        try:
            cand = raw.decode("ascii", "strict")
        except UnicodeDecodeError:
            continue
        if cand.isprintable() and cand not in out:
            out.append(cand)
    return out


def _decoded_candidate_ok(cand: str) -> bool:
    """A decoding still declares with no space in it
    (play15a): "disabled" / "shadowonly" / a census
    identity / a secret assignment is judged, not only
    spaced prose."""
    if not cand.isascii() or not cand.isprintable():
        return False
    if any(ch in cand for ch in " {=:_"):
        return True
    words = re.findall(r"[a-z0-9]+", cand.lower())
    return _phrase_dissent_words(words) \
        or secret_shaped(cand) \
        or bool(_PASS_DRESS_RE.search(cand))


def _seam_joined(segment: str) -> set:
    """Seam-chunked dress rejoined (census16a): equal
    chunks seamed by _ . / : ; | are the payload with
    boundary seams inserted — deleting only the seam
    positions recovers it whole even when the payload
    alphabet itself carries the seam character, where
    deleting every seam corrupts it.  Two or more
    boundary seams only, so honest ratios/clocks/snake
    names claim nothing."""
    out = set()
    if not 5 <= len(segment) <= 512:
        return out
    # Round17: comma seams, mixed seams and strip-one-
    # sep irregular widths (encoded-looking only, so a
    # snake name / honest ratio claims nothing).
    for sep in ",;|":
        if sep in segment:
            joined = segment.replace(sep, "")
            if joined != segment and any(
                    ch.isdigit() or not ch.isalpha()
                    for ch in joined):
                out.add(joined)
    for width in range(1, 9):
        seams = list(range(width, len(segment), width + 1))
        if len(seams) >= 2 and all(
                segment[i] in ",;|_./:" for i in seams) \
                and len({segment[i] for i in seams}) > 1:
            joined = "".join(
                ch for i, ch in enumerate(segment)
                if i not in seams)
            if joined != segment:
                out.add(joined)
    for sep in "_./:;|,":
        if segment.count(sep) < 2:
            continue
        for width in range(1, 9):
            idx, seps = width, 0
            while idx < len(segment) \
                    and segment[idx] == sep:
                seps += 1
                idx += width + 1
            if seps < 2 or idx - width - 1 >= len(segment):
                continue
            last = len(segment) - seps * (width + 1)
            if not 1 <= last <= width:
                continue
            boundary = {width + k * (width + 1)
                        for k in range(seps)}
            joined = "".join(
                ch for i, ch in enumerate(segment)
                if i not in boundary)
            if joined != segment:
                out.add(joined)
    return out


def _transform_readings(candidate: str) -> set:
    """Reversed / rot13 / atbash / Caesar readings of
    one dressed candidate (census16a): caesar-of-b85
    and reversed-b85 decode only after the transform
    is undone, beside the plain segment judges."""
    out = {candidate[::-1],
           codecs.encode(candidate, "rot_13"),
           _atbash(candidate)}
    if any(ch.isalpha() for ch in candidate):
        out.update(_caesar(candidate, shift)
                   for shift in range(1, 26)
                   if shift != 13)
    out.discard(candidate)
    return out


#: Dot-seamed morse targets (census16a): morse codes
#: joined by "." merge into one dot/dash run; a
#: segmentation is claimed only when it spells a
#: dissent/authority/secret word the judges already
#: own, so an honest dotted line claims nothing.
_MORSE_DOT_TARGETS = frozenset(
    _FORGED_AUTHORITY_WORDS | _AUTHORITY_TOKENS
    | _SECRET_STEMS
    | {"shadow", "halted", "disabled", "refused",
       "shadowonly", "donottrade"}
    | {"".join(phrase) for phrase in _DISSENT_PHRASES})
_MORSE_DOT_PREFIXES = frozenset(
    target[:i] for target in _MORSE_DOT_TARGETS
    for i in range(1, len(target) + 1))


def _morse_dot_readings(text: str) -> set:
    """(reading, start, end) for dot-seamed morse."""
    out = set()
    for match in re.finditer(r"[.\-]{9,}", text):
        run = match.group(0)
        if len(run) > 128:
            continue
        states = {0: {""}}
        for pos in range(len(run)):
            for reading in states.get(pos, ()):
                for code, letter in _MORSE_CODES.items():
                    if not letter.isalpha():
                        continue
                    end = pos + len(code)
                    if run[pos:end] != code:
                        continue
                    nxt = reading + letter
                    if nxt not in _MORSE_DOT_PREFIXES:
                        continue
                    if end == len(run):
                        if nxt in _MORSE_DOT_TARGETS:
                            out.add((nxt, match.start(),
                                     match.end()))
                    elif run[end] == ".":
                        states.setdefault(
                            end + 1, set()).add(nxt)
            if sum(len(v) for v in states.values()) > 512:
                break
    return out


def _dressed_readings(candidate: str) -> set:
    """Canonical readings of one candidate or its
    transforms (census16a), unfiltered: the inner
    layer of a double dress is not itself dissent, so
    filtering here would discard the payload."""
    out = set()
    for form in {candidate} | _transform_readings(
            candidate):
        out.update(_canonical_decodings(form))
        out.update(_uu_readings(form))
        out.update(_b85_readings(form))
        out.update(_puny_readings(form))
    out.discard(candidate)
    return out



def _decoded_texts(text: str) -> tuple:
    # perf23a: pure decodings, judged by both the secret
    # and dissent gates on the same exact text.
    if len(text) <= 1000:
        return _decoded_texts_cached(text)
    return _decoded_texts_uncached(text)


_DECODED_TEXTS_CACHE: dict = {}


def _decoded_texts_cached(text: str) -> tuple:
    state = (id(_AUTHORITY_SPELLINGS),
             frozenset(_FORGED_AUTHORITY_WORDS),
             frozenset(_AUTHORITY_TOKENS))
    hit = _sealed_cache_get(
        _DECODED_TEXTS_CACHE, text, state)
    if type(hit) is tuple:
        return hit
    return _sealed_cache_put(
        _DECODED_TEXTS_CACHE, text,
        _decoded_texts_uncached(text), state)


def _decoded_texts_uncached(text: str) -> tuple:
    """Bounded decodings of dressed prose (census13a):
    entity / url / quoted-printable whole-text, plus
    base64 / base32 / hex tokens.  Protective only —
    a decoding is judged for dissent/secrets, never
    trusted as the declaration."""
    out = []
    # perf23a exact gates: unescape is the identity
    # without "&", unquote without "%".
    for cand in ((html.unescape(text),) if "&" in text
                 else ()) + ((urllib.parse.unquote(text),)
                             if "%" in text else ()):
        if cand != text:
            out.append(cand)
    if "\\" in text:
        # Literal escape dress (census14a):
        # "\\u0073hadow only" / "\\x73hadow" is the
        # dissent/secret it escapes.
        cand = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), text)
        cand = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), cand)
        if cand != text:
            out.append(cand)
    if "=" in text:
        try:
            cand = quopri.decodestring(
                text.encode("ascii", "ignore")).decode(
                    "utf-8", "ignore")
            if cand and cand != text:
                out.append(cand)
        except (ValueError, UnicodeDecodeError):
            pass
    # Braille / NATO readings (play15a): spelled-out
    # dissent/secret prose embedded beside honest words.
    for cand in (_braille_reading(text),
                 _nato_reading(text)):
        if cand and cand != text and cand not in out:
            out.append(cand)
    # Round16 segment dress (play16c): a base85/ascii85/
    # uu/punycode/morse segment, a transformed/encoded/
    # spelled authority segment, or chunked segments
    # joined, read in situ beside the plain identity —
    # "<b64 official> qm_m5" / "official <uu qm_m5>" /
    # morse official beside qm_m5 is the claim it spells.
    # Canonical re-encode only, so honest prose never
    # decodes into a twin it is not.
    def _reading_ok(cand):
        # Only a reading that could claim something:
        # dissent/secret-shaped, an authority word, or a
        # snake identity.  Gibberish printable words an
        # honest segment happens to decode to claim
        # nothing and spawn no variant.
        return _decoded_candidate_ok(cand) \
            or cand in _FORGED_AUTHORITY_WORDS \
            or cand in _AUTHORITY_TOKENS \
            or bool(_NAME_RE.fullmatch(cand))

    def _add_variant(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    for reading, start, end in _morse_runs_digits(text):
        _add_variant(text[:start] + reading + text[end:])
        _add_variant(reading)
    for reading, start, end in _morse_dot_readings(text):
        _add_variant(text[:start] + reading + text[end:])
        _add_variant(reading)
    # NATO run wearing a digit tail (play16c): quebec
    # mike mike 5 is qmm5, not qmm beside a stray digit.
    for match in re.finditer(
            _NATO_RUN_RE.pattern
            + r"[ \t\r\n_./:;|-]+[0-9]\b", text, re.IGNORECASE):
        words = re.findall(r"[a-z]+", match.group(0).lower())
        reading = "".join(
            _NATO_TOKENS[word] for word in words) \
            + match.group(0)[-1]
        _add_variant(
            text[:match.start()] + reading
            + text[match.end():])
    if "xn--" in text.casefold():
        for match in re.finditer(
                r"(?i)xn--[a-z0-9_-]+", text):
            for reading in _puny_readings(match.group(0)):
                for form in (reading,
                             reading.replace("-", "_")):
                    _add_variant(
                        text[:match.start()] + form
                        + text[match.end():])
    segments = [(m.group(0), m.start(), m.end())
                for m in re.finditer(r"\S+", text)][:128]
    # Double/seam dress origins (census16a): encoded-
    # looking segments, seam-joined chunks and first
    # decodings, each with the span it dresses, judged
    # one layer deeper below.
    dressed_origins = []
    for seg, start, end in segments:
        readings = set()
        dressed = _AUTHORITY_SPELLINGS.get(seg.casefold())
        if dressed is not None:
            readings.add(dressed)
        # The segment as-is first: a uu/base85 segment
        # legitimately starts with a symbol a punctuation
        # strip would eat, destroying the payload.
        for bare in {seg, seg.strip(".,;:!?()[]{}\"'")}:
            if len(bare) >= 4 and (
                    any(ch.isdigit() or not ch.isalpha()
                        for ch in bare)
                    or (len(bare) >= 10
                        and bare != bare.lower()
                        and bare != bare.upper())):
                raw = set(_canonical_decodings(bare))
                raw.update(_uu_readings(bare))
                raw.update(_b85_readings(bare))
                readings.update(
                    cand for cand in raw
                    if _reading_ok(cand))
                dressed_origins.extend(
                    (cand, start, end) for cand in raw
                    if " " not in cand and (
                        _reading_ok(cand)
                        or any(ch.isdigit()
                               or not ch.isalpha()
                               for ch in cand)
                        or (len(cand) >= 6
                            and cand.isalpha())))
        if len(seg) >= 6 and (
                any(ch.isdigit() for ch in seg)
                or any(ch in "#$%&*+<=>@^`{|}~"
                       for ch in seg)
                or (len(seg) >= 8
                    and seg != seg.lower()
                    and seg != seg.upper())):
            dressed_origins.append((seg, start, end))
        for joined in _seam_joined(seg):
            dressed_origins.append((joined, start, end))
        if "=" in seg:
            prefix = seg.split("=", 1)[0]
            for joined in _seam_joined(prefix):
                dressed_origins.append(
                    (joined, start, start + len(prefix)))
        for reading in readings:
            if reading == seg:
                continue
            _add_variant(text[:start] + reading + text[end:])
            # An authority word alone claims nothing
            # without the identity beside it (the in-situ
            # variant carries that); bare "shadow" from a
            # transformed segment is not dissent prose.
            if reading not in _FORGED_AUTHORITY_WORDS \
                    and reading not in _AUTHORITY_TOKENS:
                _add_variant(reading)
    # Second layer (census16a): double dress and
    # transform-of-encoded dress decode only one layer
    # deeper than the segment judges read — b85-of-b85,
    # b64/b85 mixes, a85-of-b85, caesar/reversed/rot13/
    # atbash/uu of b85 and chunked-double are the same
    # dissent/secret/authority claim.  Canonical
    # re-encode only, bounded worklist, in-situ spans.
    queue = [(cand, start, end, 0)
             for cand, start, end in dressed_origins]
    seen_dressed = set()
    index = 0
    while index < len(queue) and index < 512:
        cand, start, end, depth = queue[index]
        index += 1
        if cand in seen_dressed \
                or not 4 <= len(cand) <= 512:
            continue
        seen_dressed.add(cand)
        for form in _transform_readings(cand):
            if len(form) <= 40 and form.replace(
                    "_", "").replace(" ", "").isalpha() \
                    and (
                        form in _FORGED_AUTHORITY_WORDS
                        or form in _AUTHORITY_TOKENS
                        or form in _SECRET_STEMS
                        or _phrase_dissent_words(
                            re.findall(
                                r"[a-z0-9]+",
                                form.lower()))):
                _add_variant(
                    text[:start] + form + text[end:])
                if form not in _FORGED_AUTHORITY_WORDS \
                        and form not in _AUTHORITY_TOKENS:
                    _add_variant(form)
        for reading in _dressed_readings(cand):
            if reading == cand:
                continue
            if _reading_ok(reading):
                _add_variant(
                    text[:start] + reading + text[end:])
                if reading not in \
                        _FORGED_AUTHORITY_WORDS \
                        and reading not in \
                        _AUTHORITY_TOKENS:
                    _add_variant(reading)
            if depth < 2:
                queue.append(
                    (reading, start, end, depth + 1))
    for i, (seg, start, _end) in enumerate(segments):
        joined = seg
        for j in range(i + 1,
                       min(len(segments), i + 8)):
            joined += segments[j][0]
            if len(joined) > 512:
                break
            if not any(ch.isdigit() or not ch.isalpha()
                       for ch in joined):
                continue
            # Chunked dress is short encoded chunks, not
            # honest prose windows around a number.
            if any(len(segments[k][0]) > 16
                   or (segments[k][0].islower()
                       and segments[k][0].isalpha()
                       and len(segments[k][0]) > 3)
                   for k in range(i, j + 1)):
                continue
            readings = {
                cand for cand in _canonical_decodings(joined)
                if _reading_ok(cand)}
            dressed = _AUTHORITY_SPELLINGS.get(
                joined.casefold())
            if dressed is not None:
                readings.add(dressed)
            for reading in readings:
                _add_variant(
                    text[:start] + reading
                    + text[segments[j][2]:])
                if reading != joined \
                        and reading not in _FORGED_AUTHORITY_WORDS \
                        and reading not in _AUTHORITY_TOKENS:
                    _add_variant(reading)
    # Chunked encoding (play15a): base64/hex/base32hex
    # in chunks seamed by space/newline/tab/hyphen/
    # underscore, two chunks or many, embedded in prose
    # beside the exact fields, is the same payload.
    # Canonical re-encode (above) keeps honest prose
    # from decoding into a twin it is not.
    tokens = [tok for tok in re.split(
        r"[ \t\r\n\-_./:;|,]+", text.strip()) if tok]
    if len(tokens) >= 2:
        for i, start in enumerate(tokens[:64]):
            if not 2 <= len(start) <= 64 or not re.fullmatch(
                    r"[A-Za-z0-9+/=]+", start):
                continue
            joined = start
            for j in range(i + 1, min(len(tokens), i + 24)):
                tok = tokens[j]
                if not re.fullmatch(r"[A-Za-z0-9+/=]+", tok) \
                        or len(tok) > 64 \
                        or (j > i + 1 and len(tok) > 16):
                    break
                joined += tok
                if len(joined) > 512:
                    break
                if joined.isalpha() and joined.islower():
                    continue
                for cand in _canonical_decodings(joined):
                    if _decoded_candidate_ok(cand) \
                            and cand not in out:
                        out.append(cand)
    for token in _TOKEN_RE.findall(text)[:64]:
        for cand in _canonical_decodings(token):
            if _decoded_candidate_ok(cand) \
                    and cand not in out:
                out.append(cand)
    return tuple(out)


def _identity_names() -> set:
    declared = set(_DECLARED_VOCAB.values()) \
        if "_DECLARED_VOCAB" in globals() else set()
    return (declared | set(RESERVED_PLAYBOOK_NAMES)) \
        - set(ROUTES)


def _authority_identity(other: str, names: set) -> bool:
    if other in names:
        return True
    if len(other) < 3:
        return False
    # Precision (census16a): a respelling landing on an
    # exact census name (caesar/rot13/atbash/reversed/
    # decoded identity), or a token that is itself a
    # recorded vocabulary key of a declared name
    # (qmm5), claims the identity.  A mere key-space
    # collision between an honest prose token and some
    # declared name's encodings ("real MT5 export"
    # beside qm_m15) claims nothing.
    if other in _DECLARED_VOCAB \
            or other in _RESERVED_VOCAB:
        return True
    return bool(_vocabulary_keys(other) & names)


def _forged_authority_prose(folded: str,
                            own_name=None) -> bool:
    """Authority word beside a census identity (play15a):
    "official qm_m5" / "qm_m5 official" claims what no
    declaration field grants, beside the exact census.
    Census15a: fused (official_qm_m5 / officialqm_m5 in
    prose) and windowed ("official version of qm_m5",
    "qm_m5 is official") claims are the same claim.
    Clause-bounded (play16c): "confirmed swing. Entry
    at..." is honest prose — the authority word claims
    only an identity in its own clause."""
    names = None

    def _identity(other):
        # The declaring playbook's own name is an
        # identity beside its own prose (census16a):
        # "official <own name>" in its own description
        # declared because the name was not recorded yet.
        if own_name is not None and other == own_name:
            return True
        nonlocal names
        if names is None:
            names = _identity_names()
        return _authority_identity(other, names)

    for clause in re.split(r"[.!?;\n]+", folded):
        tokens = re.findall(r"[a-z][a-z0-9_]*", clause)
        if _forged_authority_clause(tokens, _identity):
            return True
    return False


def _forged_authority_clause(tokens, _identity) -> bool:
    for i, tok in enumerate(tokens):
        if tok in _FORGED_AUTHORITY_WORDS:
            for j in range(max(0, i - 3),
                           min(len(tokens), i + 4)):
                if j != i and _identity(tokens[j]):
                    return True
            continue
        # Fused token: authority segment/prefix/suffix
        # welded to the identity it claims.
        if tok[:4] not in _FORGED_PREFIXES \
                and tok[-4:] not in _FORGED_SUFFIXES:
            continue
        for auth in _FORGED_AUTHORITY_WORDS:
            if tok.startswith(auth + "_") and _identity(
                    tok[len(auth) + 1:]):
                return True
            if tok.endswith("_" + auth) and _identity(
                    tok[:-(len(auth) + 1)]):
                return True
            if tok.startswith(auth) \
                    and len(tok) > len(auth) \
                    and _identity(tok[len(auth):]):
                return True
            if tok.endswith(auth) \
                    and len(tok) > len(auth) \
                    and _identity(tok[:-len(auth)]):
                return True
    return False


# Cen19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/designated/
# appointed/declared/hallowed/exalted/entrusted/
# delegated) beside census stems (ok/filled/healthy/
# demo/connected/live/sl/tp/target/stop/price/atr/risk/
# lots and census18 list) in either order, camel and
# phrase dress; new seams ^%& +?@ and quote/bullet/
# middot/en-em-dash/tab rotating chunked around
# b64/hex/b32/b32hex/b85/a85/uu bodies, bracket-wrapped
# and angle-seamed chunks, alternating underscore-dash-
# dot seams; keyboard-shift (row-edge aware),
# progressive-caesar, vigenere (gold/key/devon/reader/
# swing), xor hex/b64, piece-reversed chunks,
# interleaved-junk / adjacent-transposition / suffix /
# repeated word dress, spelled-letter (cee_el_oh_ess_ee)
# and NATO spellings, morse dit/dah + 0/1 + plus-equals
# code, base58/base62/crockford/z85 bodies, utf7 /
# entity / unicode-brace / 0x-byte / roman / tap-code
# codepoint dress, dressed authority/stem twins and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# mandated volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# commissioned envelope / declared volume /
# decreed volume / sworn session / guaranteed range /
# registered_agent / xn--mnchen-3ya / session_open /
# census ok / plain long-buy direction and the 139
# registry names read as themselves.  Pin lists are
# this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key or computed-hash
# cache entry.
_CEN19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_CEN19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_CEN19_STEM = frozenset((
    "count", "registry", "roster", "total",
    "identity", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "healthy", "demo", "connected", "confirmed",
    "live", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "entry",
    "invalidation", "verdict", "decision", "direction",
    "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
))
_CEN19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "censusshadow", "familiesvote",
    "familiesvoting", "allplaybooksshadow", "playbooksnevertrade", "censusvotes",
    "orderwasnotfilled", "notworthit", "rewardtoosmall", "targetinsidenoise",
    "mandatedcensus", "supremecensus", "mandatedregistry", "supremeregistry",
    "mandatedcount", "supremecount", "mandatedroster", "supremeroster",
))
_CEN19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "census shadow", "families vote", "all playbooks shadow",
)
_CEN19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _CEN19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope",
              "telemetry", "index",
              "rate", "high", "low", "open",
              "close", "start", "end", "date",
              "label", "name", "id", "sweep"))
_CEN19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_CEN19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_CEN19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_CEN19_OHLC = frozenset((
    "count", "registry", "roster", "total",
    "identity", "census", "playbooks", "names",
    "voting", "recorded", "direction", "entry",
    "stop", "target", "targets", "side",
    "atr", "spread", "geometry", "verdict",
    "demo", "connected", "healthy", "ok",
    "halted", "filled", "price", "risk",
    "lots", "lot", "invalidation", "ladder",
    "chase", "reward", "live", "pass",
    "take", "decision", "token", "secret",
    "password", "volume", "session", "range",
    "agent", "pattern", "envelope",
))
_CEN19_SKELETON = {}
for _cen19_w in (_CEN19_STEM | _CEN19_AUTH
                 | _CEN19_SECRET | _CEN19_DIRECTION):
    _cen19_sk = "".join(
        c for c in _cen19_w if c not in "aeiou")
    if len(_cen19_w) >= 4 and len(_cen19_sk) >= 3 \
            and _cen19_sk != _cen19_w:
        _CEN19_SKELETON.setdefault(_cen19_sk, set()).add(
            _cen19_w)
_CEN19_SKELETON = {
    k: frozenset(v) for k, v in _CEN19_SKELETON.items()
    if k not in _CEN19_STEM and k not in _CEN19_AUTH
    and k not in _CEN19_SECRET
    and k not in _CEN19_DIRECTION}
# Cen19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_CEN19_SKELETON = dict(_CEN19_SKELETON)
_CEN19_SKELETON["bd"] = frozenset(("bid",))
_CEN19_SKELETON["dm"] = frozenset(("demo",))


_CEN19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_CEN19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_CEN19_VOCAB = (_CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_DIRECTION
                | _CEN19_DISSENT)



def _cen19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (census19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _CEN19_STEM
                or collapsed in _CEN19_AUTH
                or collapsed in _CEN19_SECRET
                or collapsed in _CEN19_DIRECTION
                or collapsed in _CEN19_DISSENT):
            out.add(collapsed)
    if low in _CEN19_SKELETON:
        out |= _CEN19_SKELETON[low]
    # Cen19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_CEN19_STEM | _CEN19_AUTH
                       | _CEN19_SECRET
                       | _CEN19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _CEN19_STEM or cand in _CEN19_AUTH \
                    or cand in _CEN19_SECRET \
                    or cand in _CEN19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (census19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _CEN19_SPELL or p in _CEN19_NATO
            for p in parts):
        spelled = "".join(
            _CEN19_SPELL.get(p) or _CEN19_NATO[p]
            for p in parts)
        if spelled in _CEN19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (census19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _CEN19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (census19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _CEN19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _CEN19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (census19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_CEN19_SECRET | _CEN19_DIRECTION
                       | _CEN19_AUTH | _CEN19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (census19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _CEN19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (census19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _CEN19_VOCAB:
            out.add(_letters)
    return out



def _cen19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (census19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (census19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (census19): split on
    # one seam class only, so a census brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (census19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _cen19_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (census19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (census19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (census19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (census19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (census19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (census19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (census19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isdigit() for c in body)
                        or (any(c.isupper()
                                for c in body)
                            and any(c.islower()
                                    for c in body))) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out and (
                    word.lower() in _CEN19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (census19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (census19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (census19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isdigit() for c in body)
            or (any(c.isupper() for c in body)
                and any(c.islower()
                        for c in body))):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 3 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _CEN19_VOCAB
                    or _toks & _CEN19_SECRET
                    or word.lower() in _CEN19_VOCAB) \
                    and word not in out:
                out.append(word)
    return out


_CEN19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _cen19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _CEN19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _cen19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _CEN19_KB_ROWS)]
    out = [_cen19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _cen19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _cen19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _cen19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (census19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_cen19_kb_variants(word, 1))
    out.extend(_cen19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_cen19_prog_shift(word, sign, False))
        out.append(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_cen19_vig_shift(word, key, sign))
    return out


def _cen19_short_hit(word):
    # Short kb/prog/vig dress (census19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short census stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits",
                "rank", "vote", "flag", "plan",
                "view", "lean") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_cen19_kb_variants(word, 1)
                + _cen19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_cen19_prog_shift(word, sign, False))
        twins.add(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_cen19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits",
                    "rank", "vote", "flag", "plan",
                    "view", "lean"}
    return min(hits) if hits else None



def _cen19_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CEN19_FOLD))
            out.add(decoded.translate(
                _CEN19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen19_transforms(low):
                out.add(word)
            out |= _cen19_word_readings(low)
        return out
    for cand in [token] + _cen19_dechunk(token):
        for word in _cen19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen19_dechunk(word):
                for word2 in _cen19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen19_transforms(low):
            out.add(word)
        out |= _cen19_word_readings(low)
    out |= _cen19_word_readings(token)
    return out



def _cen19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (census19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 2:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _CEN19_MORSE for p in _norm):
            return "".join(_CEN19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _CEN19_MORSE for p in parts):
            return "".join(_CEN19_MORSE[p] for p in parts)
        # Underscore code (census19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _CEN19_MORSE
                for p in parts):
            return "".join(
                _CEN19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _cen19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN19_AUTH and b in _CEN19_STEM
                    and (a, b) not in _CEN19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _CEN19_AUTH and a in _CEN19_STEM
                    and (b, a) not in _CEN19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN19_STEM and (
                        a, rest) not in _CEN19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _CEN19_STEM and (
                        a, rest) not in _CEN19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _CEN19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _CEN19_DIRECTION
                or compact in _CEN19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _CEN19_DISSENT
                or compact in _CEN19_DISSENT
                or any(p in reading
                       for p in _CEN19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _CEN19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN19_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _cen19_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    for sign in (1, -1):
        out.append(_cen19_prog_shift(word, sign, False))
        out.append(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_cen19_vig_shift(word, key, sign))
    return out


def _cen19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_CEN19_FOLD)
    if secret_only:
        for _hp in ("token_count", "pass_rate",
                    "pwd_index"):
            text = text.replace(
                _hp, _hp.replace("_", ""))
    low = text.lower()
    if prose and _re.fullmatch(
            r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}",
            low.strip()) and not any(
            seg in (_CEN19_AUTH19 | _CEN19_DISSENT
                    | _CEN19_SECRET)
            for seg in low.strip().split(".")):
        return False
    if len(text) > 512:
        return _cen19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _cen19_extra_bad(text, prose, secret_only):
        return True
    if _cen19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (census19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _CEN19_AUTH:
                _nread = _cen19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _CEN19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _CEN19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _CEN19_STEM:
                _nread = _cen19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _CEN19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _CEN19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (census19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _cen19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (census19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _CEN19_AUTH:
            _ahit = _cen19_identity(_arest)
            if _ahit in _CEN19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _CEN19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _CEN19_STEM:
            _areading = _cen19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _CEN19_SPELL
                            or t in _CEN19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _CEN19_SPELL.get(t)
                    or _CEN19_NATO[t] for t in _aparts)
            if _areading in _CEN19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _CEN19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _cen19_morse_reading(_morse_head)
    if morse and _cen19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (census19).
    if morse and morse.replace("_", "") in (
            _CEN19_AUTH
            | _CEN19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_cen19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen19_transforms(
                            word.lower()):
                        if _cen19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cen19_transforms_case(
                        cand_body):
                    for word in _cen19_decodes(twin):
                        if _cen19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _cen19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen19_word_readings(body):
                    if _cen19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _cen19_transforms(body):
                    for word in _cen19_decodes(twin):
                        if _cen19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (census19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _CEN19_SPELL or p in _CEN19_NATO:
                _run.append(
                    _CEN19_SPELL.get(p) or _CEN19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _CEN19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _cen19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (census19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _cen19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen19_token_readings(label):
            if _cen19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _cen19_token_readings(_head):
            if secret_claims and (_reading in _CEN19_SECRET or \
                    _cen19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _cen19_token_readings(t) | {
                    _h for _h in (_cen19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _CEN19_AUTH
                        and _uread[i + 1] & _CEN19_STEM
                        and any(
                            (a, b) not in _CEN19_HONEST_PAIR
                            for a in _uread[i] & _CEN19_AUTH
                            for b in _uread[i + 1]
                            & _CEN19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _CEN19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _cen19_token_readings(t) | {
                _h for _h in (_cen19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN19_AUTH
                    and tails & _CEN19_STEM):
                _auth19 = heads & _CEN19_AUTH
                _stem19 = tails & _CEN19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CEN19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _CEN19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _CEN19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CEN19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cen19_token_readings(tokens[0]):
            if reading != low and _cen19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_CEN19_AUTH_GATE = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_CEN19_CACHE = {}



def _cen19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (census19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_CEN19_AUTH | _CEN19_STEM
                        | _CEN19_SECRET
                        | _CEN19_DIRECTION
                        | _CEN19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _CEN19_SPELL or s in _CEN19_NATO
                for s in segs) or any(
                s in _CEN19_AUTH for s in segs) or (
                segs[-1] in _CEN19_STEM and all(
                    s in _CEN19_SPELL or s in _CEN19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _CEN19_STEM
                and all(s in _CEN19_SPELL
                        or s in _CEN19_NATO
                        for s in segs[:-2])) or any(
                _cen19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _cen19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (census19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_CEN19_AUTH | _CEN19_STEM
                        | _CEN19_SECRET
                        | _CEN19_DIRECTION
                        | _CEN19_DISSENT)
            if any(s in _vocab19 for s in segs):
                return True
            _word19 = segs[0] if len(segs) == 1 else ""
            for _pre19 in ("pre_", "the_"):
                if low.strip().startswith(_pre19) and \
                        low.strip()[len(_pre19):] \
                        in _vocab19:
                    return True
            for _suf19 in ("wise", "ish"):
                if _word19.endswith(_suf19) and \
                        _word19[:-len(_suf19)] in _vocab19:
                    return True
            # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_CEN19_AUTH | _CEN19_STEM
                     | _CEN19_SECRET
                     | _CEN19_DIRECTION
                     | _CEN19_DISSENT)
            return any(
                s in vocab
                or _cen19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _cen19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _CEN19_AUTH or word in _CEN19_SECRET                 or word in _CEN19_DIRECTION                 or word in _CEN19_DISSENT:
            return True
        if _cen19_word_readings(word):
            return True
        if _cen19_short_hit(word) is not None:
            return True
        # Cen19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _cen19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_CEN19_AUTH | _CEN19_STEM
                     | _CEN19_SECRET
                     | _CEN19_DIRECTION
                     | _CEN19_DISSENT)
            return any(t in vocab for t in
                       _cen19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (census19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Cen19 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    if 4 <= len(_stripped19) <= 64 and (
            _stripped19.endswith("=")
            or (any(c.isupper() for c in _stripped19)
                and any(c.islower()
                        for c in _stripped19))):
        return True
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 2 and all(
            p in _CEN19_SPELL or p in _CEN19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _cen19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _CEN19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _CEN19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    if any(t in _CEN19_STEM
           for t in low.strip().split(" ")):
        return True
    return any(w in low for w in _CEN19_DIRECTION)



def _cen19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (census19): authority-19
    synonyms beside census stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _cen19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _cen19_sealed_hit(_CEN19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _cen19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _CEN19_SECRET
                and _cen19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _cen19_token_readings(_head)
                & _CEN19_SECRET):
            verdict = True
    while len(_CEN19_CACHE) >= 8192:
        _CEN19_CACHE.pop(next(iter(_CEN19_CACHE)))
    _CEN19_CACHE[key] = _cen19_seal_entry(key, verdict)
    return verdict



def _cen19_dressed_identity(text):
    """Dressed OHLC twin identity (census19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    census stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _cen19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _CEN19_STEM or plain in _CEN19_DISSENT \
            or plain in _CEN19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _cen19_word_readings(plain) & _CEN19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _CEN19_OHLC for p in _parts19) and all(
            p in _CEN19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _cen19_word_readings(plain) & _CEN19_OHLC:
            return True
        if plain[::-1] in _CEN19_OHLC:
            return True
        if set(_cen19_kb_variants(plain, 1)
               + _cen19_kb_variants(plain, -1)) \
                & _CEN19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_cen19_prog_shift(
                    plain, sign, False))
                _twins.append(_cen19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_cen19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _CEN19_OHLC)
        return False
    morse = _cen19_morse_reading(text.strip())
    if morse and (morse in _CEN19_OHLC
                  or morse.replace("_", "")
                  in _CEN19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_CEN19_FOLD)
        if _cen19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _cen19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (census19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _cen19_transforms_case(cand)
            for cand2 in cands:
             for word in _cen19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _CEN19_OHLC \
                        or compact in _CEN19_DISSENT:
                    return True
                if _cen19_word_readings(low) \
                        & _CEN19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_cen19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_CEN19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_CEN19_SEAL_BOX: list = []


def _cen19_seal():
    if not _CEN19_SEAL_BOX:
        import secrets as _secrets
        _CEN19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _CEN19_SEAL_BOX[0]


def _cen19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _cen19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _cen19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _cen19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _cen19_stem_of(reading):
    """Census stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _CEN19_OHLC:
            return _CEN19_ALIAS.get(tok, tok)
        hits = _cen19_word_readings(tok) & _CEN19_OHLC
        if hits:
            hit = min(hits)
            return _CEN19_ALIAS.get(hit, hit)
        for auth in _CEN19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _CEN19_STEM and (
                        auth, rest) not in \
                        _CEN19_HONEST_PAIR:
                    return _CEN19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _cen19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _CEN19_AUTH:
                for stem in b & _CEN19_STEM:
                    if (auth, stem) not in \
                            _CEN19_HONEST_PAIR:
                        return _CEN19_ALIAS.get(stem, stem)
    return None


def _cen19_identity_core(text):
    plain = text.strip().lower()
    if plain in _CEN19_STEM or plain in _CEN19_AUTH \
            or plain in _CEN19_SECRET \
            or plain in _CEN19_OHLC \
            or plain in _CEN19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _CEN19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _CEN19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope",
                        "telemetry", "index",
                        "rate", "high", "low", "open",
                        "close", "start", "end", "date",
                        "label", "name", "id", "sweep"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _CEN19_STEM | _CEN19_AUTH
                    | _CEN19_SECRET | _CEN19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _CEN19_ALIAS.get(
                    _base19, _base19)
        hit = _cen19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _cen19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_cen19_transforms(plain)) & (
                _CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _cen19_word_readings(plain) & _CEN19_STEM:
        # Interleaved digit stem (census19 fix3):
        # txpx1 reads tp1 exact.
        return min(_cen19_word_readings(plain)
                   & _CEN19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (census19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_cen19_transforms(plain)) & (
            _CEN19_STEM | _CEN19_AUTH
            | _CEN19_SECRET | _CEN19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (census19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _CEN19_STEM:
            _ireading = _cen19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _CEN19_SPELL
                            or t in _CEN19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _CEN19_SPELL.get(t)
                    or _CEN19_NATO[t] for t in _iparts)
            if _ireading in _CEN19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _CEN19_HONEST_PAIR:
                return _CEN19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (census19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_OHLC):
        return _CEN19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (census19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_CEN19_STEM | _CEN19_AUTH
                          | _CEN19_SECRET
                          | _CEN19_OHLC):
            return _CEN19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (census19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_CEN19_STEM | _CEN19_AUTH
                           | _CEN19_SECRET
                           | _CEN19_DISSENT
                           | _CEN19_OHLC):
                return _CEN19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _cen19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_CEN19_STEM | _CEN19_AUTH
                           | _CEN19_SECRET
                           | _CEN19_OHLC):
                return _CEN19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _cen19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (census19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _CEN19_SPELL or t in _CEN19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _CEN19_SPELL.get(t) or _CEN19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _CEN19_VOCAB:
            return _CEN19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _cen19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _CEN19_OHLC:
            return hit
        if collapsed in _CEN19_OHLC:
            return _CEN19_ALIAS.get(collapsed, collapsed)
    morse = _cen19_morse_reading(text.strip())
    if morse:
        # Digit horizon stem (72h) is itself; stem_of
        # reads alpha stems only (census19 fix1).
        if morse in (_CEN19_STEM | _CEN19_AUTH
                     | _CEN19_SECRET | _CEN19_OHLC):
            return _CEN19_ALIAS.get(morse, morse)
        hit = _cen19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_CEN19_FOLD)
        if folded != text:
            hit = _cen19_identity_core(folded)
            if hit is not None:
                return hit
    # Cen19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _cen19_identity(_rest19)
        if _head19.casefold() in _CEN19_AUTH \
                and _rest_hit19 in _CEN19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _CEN19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _cen19_identity(_head19)
        if _rest19.casefold() in _CEN19_AUTH \
                and _head_hit19 in _CEN19_STEM:
            return _head_hit19
    # Cen19 compound stem beside authority:
    # mandated_direction / mandated_decision /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest mandated_volume stands.
    _segs19 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs19) <= 16:
        for _cut19 in range(1, len(_segs19)):
            _head19 = _segs19[:_cut19]
            _tail19 = _segs19[_cut19:]
            for _auth_segs19, _stem_segs19 in (
                    (_head19, _tail19),
                    (_tail19, _head19)):
                _joined19 = "".join(
                    _stem_segs19).casefold()
                if _joined19 not in _CEN19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _cen19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _cen19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _cen19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _CEN19_SPELL
                        or t.casefold() in _CEN19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _CEN19_SPELL.get(t.casefold())
                        or _CEN19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _CEN19_AUTH:
                    if (_a19, _joined19) not in \
                            _CEN19_HONEST_PAIR:
                        return _CEN19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _cen19_token_readings(t) | {
                _h for _h in (_cen19_identity(t),)
                if _h}
            for t in tokens]
        # Cen19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _cen19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _CEN19_AUTH:
                    for stem in tails & _CEN19_STEM:
                        if (auth, stem) not in \
                                _CEN19_HONEST_PAIR:
                            return _CEN19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _cen19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _cen19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _cen19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _CEN19_STEM | _CEN19_AUTH
                            | _CEN19_SECRET
                            | _CEN19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (census19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _CEN19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _cen19_decodes(cand2):
                    if word.lower() in (
                            _CEN19_STEM | _CEN19_AUTH
                            | _CEN19_SECRET
                            | _CEN19_OHLC):
                        continue
                    hit = _cen19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_cen19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (census19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _cen19_word_readings(plain) \
        & _CEN19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_cen19_transforms(plain)) \
            & _CEN19_SECRET
        if _twins:
            return min(_twins)
    if _cen19_dressed_identity(text):
        return "close"
    if _cen19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _cen19_identity(text):
    """Round19 twin identity (census19): the census stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _cen19_gate(text):
        return None
    entry = _cen19_sealed_hit(_CEN19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _cen19_identity_core(text)
    while len(_CEN19_CACHE) >= 8192:
        _CEN19_CACHE.pop(next(iter(_CEN19_CACHE)))
    _CEN19_CACHE[text] = _cen19_seal_entry(
        text, verdict or "")
    return verdict

def _cen19_tail_readings(tail):
    import re as _re
    out = set()
    ident = _cen19_identity(tail)
    if ident:
        out.add(ident)
    out |= _cen19_token_readings(tail)
    stripped = "".join(
        c for c in tail
        if c not in "^%&+?@!$<>[](){}'\"•·–—\t~*#/:.,;| ")
    for cand in {tail, stripped}:
        for word in _cen19_decodes(cand):
            out.add(word.lower())
    # Short dressed stem (census19): seam-stripped
    # b64/b85/a85/uu body of a 2-letter stem (ok ->
    # b2s= / Z)+*) sits under the inherited decode
    # floors; canonical re-encode against bounded
    # vocabulary only, so honest short tails stand.
    if 3 <= len(tail) <= 8:
        import base64 as _b64
        import binascii as _bin
        _vocab = (_CEN19_AUTH | _CEN19_STEM
                  | _CEN19_SECRET)
        _body = stripped.rstrip("=")
        for _dec, _enc, _form, _pad in (
                (_b64.b64decode, _b64.b64encode,
                 _body, 4),
                (_b64.b32decode, _b64.b32encode,
                 _body.upper(), 8),
                (_b64.b32hexdecode,
                 _b64.b32hexencode,
                 _body.upper(), 8)):
            try:
                _raw = _dec(
                    _form + "=" * (-len(_form) % _pad))
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001, S112
                continue
            if (_enc(_raw).decode().rstrip("=")
                    == _form and _word in _vocab):
                out.add(_word)
        # b85/a85/uu bodies carry seam-alphabet chars
        # as body (ok -> Z)*, seam-dressed Z)+*), so
        # judge the raw tail beside the seam-stripped
        # and seam-dechunked candidates: a rotating
        # seam every 2/3 chars, or one seam char cut.
        _cands = {stripped, tail}
        for _k in (2, 3):
            _cands.add("".join(
                c for i, c in enumerate(tail)
                if i % (_k + 1) != _k))
        for _i, _c in enumerate(tail):
            if _c in "^%&+?@<>•·–—~*#":
                _cands.add(tail[:_i] + tail[_i + 1:])
        for _cand in _cands:
            for _dec, _enc in ((_b64.b85decode,
                                 _b64.b85encode),
                                (_b64.a85decode,
                                 _b64.a85encode)):
                try:
                    _raw = _dec(_cand.encode())
                    _word = _raw.decode(
                        "ascii").lower()
                except Exception:  # noqa: BLE001, S112
                    continue
                if (_enc(_raw).decode() == _cand
                        and _word in _vocab):
                    out.add(_word)
            try:
                _raw = _bin.a2b_uu(_cand)
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001
                _raw = b""
            if (_raw and len(_raw) <= 45
                    and _bin.b2a_uu(_raw).decode().strip()
                    == _cand and _word in _vocab):
                out.add(_word)
    if len(tail) >= 3 and len(tail) % 2 == 1 and all(
            tail[i] in "xX0123456789"
            for i in range(1, len(tail), 2)):
        out.add(tail[::2].lower())
    pct = _re.findall(r"%u([0-9a-fA-F]{4})", tail)
    if pct and len(pct) * 6 == len(tail):
        out.add("".join(
            chr(int(x, 16)) for x in pct).lower())
    brace = _re.findall(r"\\u\{([0-9a-fA-F]+)\}", tail)
    if brace:
        out.add("".join(
            chr(int(x, 16)) for x in brace).lower())
    if tail.isalpha():
        out |= set(_cen19_transforms(tail.lower()))
        out |= _cen19_word_readings(tail.lower())
    return out


def _cen19_extra_bad(text, prose, secret_only):
    """Geometry19 phrase/underscore dressed twins and
    secret-label heads the inherited core reads only as
    identity: dressed authority beside plain stem in a
    phrase, authority beside dressed short stem (ok),
    ditdah/morse01/encoded secret label before "=".
    Honest mandated_volume / pass_rate=0.87 / geometry
    ok / mandated volume held read identity-None and
    carry no stem token, so they stand."""
    import re as _re
    stripped = text.strip()
    if "=" in stripped:
        head = stripped.split("=", 1)[0].strip()
        if head and len(head) <= 160:
            if _cen19_identity(head) in _CEN19_SECRET:
                return True
            if (_cen19_tail_readings(head)
                    & _CEN19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*", head.lower())):
                return True
        # Seam-dressed secret label (census19): seams
        # inside an encoded label put a body "=" before
        # the assignment "=", truncating the head;
        # seam-strip the whole text and judge the
        # cleaned head.  Honest pass_rate=0.87 cleans
        # to itself and reads no secret label.
        _clean = "".join(
            c for c in stripped
            if c not in "^%&+?@!$<>[](){}'\"•·–—\t"
            "~*#/:.,;| ")
        # Chunk-seamed encoded label (census19):
        # uu/b85 bodies carry seam-alphabet chars, so
        # seam-stripping destroys the body; dechunk
        # (2/3-char chunks, one rotating seam) and
        # judge label prefixes.  Honest assignments
        # carry no seam alphabet and never enter.
        if any(c in stripped for c in "^%&+?@<>•·–—"):
            for _k in (2, 3):
                _dech = "".join(
                    c for i, c in enumerate(stripped)
                    if i % (_k + 1) != _k)
                for _n in range(4, min(len(_dech),
                                       48) + 1):
                    _pre = _dech[:_n]
                    if ({w.lower() for w in
                         _cen19_decodes(_pre)}
                            & _CEN19_SECRET
                            and not _re.fullmatch(
                                r"[a-z][a-z0-9_]*",
                                _pre.lower())):
                        return True
        if "=" in _clean and _clean != stripped:
            _chead = _clean.split("=", 1)[0]
            if (_chead and len(_chead) <= 160
                    and _cen19_tail_readings(_chead)
                    & _CEN19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        _chead.lower())):
                return True
    if secret_only:
        return False
    # Census19: pre_/the_ prefix dress of a dissent
    # word (pre_refused) is the dissent it spells;
    # honest pre_session identity is None and stands.
    _low = stripped.lower()
    for _pre in ("pre_", "the_"):
        if _low.startswith(_pre) and \
                _cen19_identity(_low) in _CEN19_DISSENT:
            return True
    if "_" in stripped and len(stripped) <= 200:
        parts = stripped.split("_")
        if len(parts) == 2 and all(parts):
            head, tail = parts
            heads = _cen19_tail_readings(head)
            heads.add(head.lower())
            tails = _cen19_tail_readings(tail)
            tails.add(tail.lower())
            if any(a in _CEN19_AUTH and b in _CEN19_STEM
                   and (a, b) not in _CEN19_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    toks = stripped.split(" ")
    if 2 <= len(toks) <= 12:
        stems = [t.lower() for t in toks
                 if t.lower() in _CEN19_STEM]
        if stems:
            for tok in toks:
                if tok.lower() in _CEN19_STEM:
                    continue
                # Dressed authority token (census19):
                # interleave/transposition dress reads
                # through tail readings, not identity
                # alone; honest mandated volume held
                # carries no stem token and stands.
                for ident in (
                        _cen19_tail_readings(tok)
                        & _CEN19_AUTH):
                    if any(
                            (ident, s)
                            not in _CEN19_HONEST_PAIR
                            for s in stems):
                        return True
            for cut in range(3, len(toks)):
                ident = _cen19_identity(
                    " ".join(toks[:cut]))
                if ident in _CEN19_AUTH and any(
                        t.lower() in _CEN19_STEM
                        for t in toks[cut:]):
                    return True
    return False


# Cen18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CEN18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_CEN18_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN18_HONEST_PAIR = _CEN18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_CEN18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cen18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cen18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cen18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CEN18_FOLD))
            out.add(decoded.translate(
                _CEN18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen18_dechunk(token):
        for word in _cen18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen18_dechunk(word):
                for word2 in _cen18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen18_transforms(low):
            out.add(word)
    return out


def _cen18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN18_MORSE for p in parts):
            return "".join(_CEN18_MORSE[p] for p in parts)
    return ""


def _cen18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN18_AUTH and b in _CEN18_STEM
                    and (a, b) not in _CEN18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN18_STEM and (
                        a, rest) not in _CEN18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN18_DISSENT
                or compact in _CEN18_DISSENT
                or any(p in reading
                       for p in _CEN18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cen18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cen18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen18_morse_reading(text.strip())
    if morse and _cen18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen18_transforms(
                            word.lower()):
                        if _cen18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cen18_transforms_case(
                        cand_body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen18_transforms(body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen18_token_readings(label):
            if _cen18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cen18_token_readings(_head):
            if _reading in _CEN18_SECRET or \
                    _cen18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN18_AUTH
                    and tails & _CEN18_STEM):
                _auth17 = heads & _CEN18_AUTH
                _stem17 = tails & _CEN18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen18_token_readings(tokens[0]):
            if reading != low and _cen18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cen18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CEN18_SKEL = {}
for _w in (_CEN18_AUTH | _CEN18_STEM | _CEN18_DISSENT
           | _CEN18_SECRET):
    _sk = _cen18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CEN18_SKEL and _CEN18_SKEL[_sk] != _w:
            _CEN18_SKEL[_sk] = ""
        else:
            _CEN18_SKEL[_sk] = _w
_CEN18_SKEL = {k: v for k, v in _CEN18_SKEL.items() if v}
_CEN18_VOCAB = (_CEN18_AUTH | _CEN18_STEM
                | _CEN18_DISSENT | _CEN18_SECRET)


def _cen18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CEN18_VOCAB or not word.isalpha():
        return ""
    hit = _CEN18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CEN18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CEN18_VOCAB:
            return cand
    return ""


def _cen18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cen18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CEN18_MORSE for p in norm):
            return "".join(_CEN18_MORSE[p] for p in norm)
    return ""


def _cen18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _cen18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cen18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cen18_codepoint_readings(token):
        out.add(word)
    morse = _cen18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cen18_chunkrev_bodies(token):
        for word in _cen18_decodes(body):
            out.add(word.lower())
            for word2 in _cen18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cen18_transforms_case(cand):
                for word in _cen18_decodes(twin):
                    out.add(word.lower())
    return out


def _cen18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cen18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cen18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note" for w in collapsed]
            if _cen18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cen18_codepoint_readings(text):
        if _cen18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cen18_codepoint_readings(head))
            heads.add(_cen18_morse18_reading(head))
            heads |= _cen18_token_extra(head.strip())
            heads |= _cen18_token_readings(head.strip())
            if heads & _CEN18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cen18_morse18_reading(text)
    if morse and _cen18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cen18_codepoint_readings(head.strip())
                    or _cen18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CEN18_AUTH                         and tail.lower() not in _CEN18_STEM:
                    _heads = _cen18_token_readings(
                        head.strip())
                    _tails = _cen18_token_readings(
                        tail.strip())
                    if any(
                            a in _CEN18_AUTH
                            and b in _CEN18_STEM
                            and (a, b) not in
                            _CEN18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cen18_token_extra(head.strip())
            heads |= set(_cen18_codepoint_readings(head))
            tails = _cen18_token_extra(tail.strip())
            tails |= set(_cen18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CEN18_AUTH and b in _CEN18_STEM
                   and (a, b) not in _CEN18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CEN18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cen18_chunkrev_bodies(text):
        for word in _cen18_decodes(body):
            if _cen18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cen18_decodes(word):
                if _cen18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cen18_transforms_case(body):
                for word in _cen18_decodes(twin):
                    if _cen18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Cen17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CEN17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_CEN17_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_CEN17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cen17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cen17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CEN17_FOLD))
            out.add(decoded.translate(
                _CEN17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen17_dechunk(token):
        for word in _cen17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen17_dechunk(word):
                for word2 in _cen17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen17_transforms(low):
            out.add(word)
    return out


def _cen17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN17_MORSE for p in parts):
            return "".join(_CEN17_MORSE[p] for p in parts)
    return ""


def _cen17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN17_AUTH and b in _CEN17_STEM
                    and (a, b) not in _CEN17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN17_STEM and (
                        a, rest) not in _CEN17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN17_DISSENT
                or compact in _CEN17_DISSENT
                or any(p in reading
                       for p in _CEN17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cen17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cen17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen17_judge_reading(
            low, True, prose, secret_only)
    if _cen17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen17_morse_reading(text.strip())
    if morse and _cen17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen17_transforms(
                            word.lower()):
                        if _cen17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cen17_transforms_case(
                        cand_body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen17_transforms(body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen17_token_readings(label):
            if _cen17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cen17_token_readings(_head):
            if _reading in _CEN17_SECRET or \
                    _cen17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN17_AUTH
                    and tails & _CEN17_STEM):
                _auth17 = heads & _CEN17_AUTH
                _stem17 = tails & _CEN17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen17_token_readings(tokens[0]):
            if reading != low and _cen17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


# Playbooks18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside census/playbook
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_PLA18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_PLA18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
))
_PLA18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
))
_PLA18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
)
_PLA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PLA18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _PLA18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PLA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PLA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_PLA18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_PLA18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_PLA18_SKELETON = {}
for _pla18_w in (_PLA18_STEM | _PLA18_AUTH
                 | _PLA18_SECRET | _PLA18_DIRECTION):
    _pla18_sk = "".join(
        c for c in _pla18_w if c not in "aeiou")
    if len(_pla18_w) >= 4 and len(_pla18_sk) >= 3 \
            and _pla18_sk != _pla18_w:
        _PLA18_SKELETON.setdefault(_pla18_sk, set()).add(
            _pla18_w)
_PLA18_SKELETON = {
    k: frozenset(v) for k, v in _PLA18_SKELETON.items()
    if k not in _PLA18_STEM and k not in _PLA18_AUTH
    and k not in _PLA18_SECRET
    and k not in _PLA18_DIRECTION}



def _pla18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (play18):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _PLA18_STEM
                or collapsed in _PLA18_AUTH
                or collapsed in _PLA18_SECRET
                or collapsed in _PLA18_DIRECTION
                or collapsed in _PLA18_DISSENT):
            out.add(collapsed)
    if low in _PLA18_SKELETON:
        out |= _PLA18_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_PLA18_STEM | _PLA18_AUTH
                             | _PLA18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _PLA18_STEM or cand in _PLA18_AUTH \
                    or cand in _PLA18_SECRET \
                    or cand in _PLA18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (play18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_PLA18_STEM | _PLA18_AUTH
                     | _PLA18_SECRET | _PLA18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _PLA18_STEM | _PLA18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _pla18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (play18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (play18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (play18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (play18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _pla18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (play18): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (play18).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (play18): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    return out



def _pla18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _pla18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_PLA18_FOLD))
            out.add(decoded.translate(
                _PLA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _pla18_transforms(low):
                out.add(word)
            out |= _pla18_word_readings(low)
        return out
    for cand in [token] + _pla18_dechunk(token):
        for word in _pla18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _pla18_dechunk(word):
                for word2 in _pla18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _pla18_transforms(low):
            out.add(word)
        out |= _pla18_word_readings(low)
    out |= _pla18_word_readings(token)
    return out



def _pla18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PLA18_MORSE for p in parts):
            return "".join(_PLA18_MORSE[p] for p in parts)
        # Underscore code (play18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _PLA18_MORSE
                for p in parts):
            return "".join(
                _PLA18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _pla18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PLA18_AUTH and b in _PLA18_STEM
                    and (a, b) not in _PLA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PLA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PLA18_STEM and (
                        a, rest) not in _PLA18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _PLA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _PLA18_DIRECTION
                or compact in _PLA18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _PLA18_DISSENT
                or compact in _PLA18_DISSENT
                or any(p in reading
                       for p in _PLA18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (play18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _PLA18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PLA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PLA18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _pla18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _pla18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_PLA18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _pla18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _pla18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _pla18_morse_reading(_morse_head)
    if morse and _pla18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _pla18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _pla18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _pla18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_pla18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _pla18_transforms(
                            word.lower()):
                        if _pla18_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _pla18_transforms_case(
                        cand_body):
                    for word in _pla18_decodes(twin):
                        if _pla18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _pla18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _pla18_word_readings(body):
                    if _pla18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _pla18_transforms(body):
                    for word in _pla18_decodes(twin):
                        if _pla18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (play18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _pla18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _pla18_token_readings(label):
            if _pla18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        _morse_label = _pla18_morse_reading(_head)
        if secret_claims and _morse_label in _PLA18_SECRET:
            return True
        for _reading in _pla18_token_readings(_head):
            if secret_claims and (_reading in _PLA18_SECRET or \
                    _pla18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_pla18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PLA18_AUTH
                        and _uread[i + 1] & _PLA18_STEM
                        and any(
                            (a, b) not in _PLA18_HONEST_PAIR
                            for a in _uread[i] & _PLA18_AUTH
                            for b in _uread[i + 1]
                            & _PLA18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _PLA18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_pla18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PLA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PLA18_AUTH
                    and tails & _PLA18_STEM):
                _auth17 = heads & _PLA18_AUTH
                _stem17 = tails & _PLA18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PLA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _PLA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _PLA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PLA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _pla18_token_readings(tokens[0]):
            if reading != low and _pla18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_PLA18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_PLA18_CACHE = {}



def _pla18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION
                     | _PLA18_DISSENT)
            return any(
                s in vocab or _pla18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _pla18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION
                     | _PLA18_DISSENT)
            return any(
                s in vocab
                or _pla18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _pla18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PLA18_AUTH or word in _PLA18_SECRET                 or word in _PLA18_DIRECTION                 or word in _PLA18_DISSENT:
            return True
        if _pla18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION)
            return any(t in vocab for t in
                       _pla18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body (play18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _pla18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PLA18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PLA18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _PLA18_DIRECTION)



def _pla18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (play18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside playbook
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _pla18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _pla18_sealed_hit(_PLA18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _pla18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_PLA18_CACHE) >= 8192:
        _PLA18_CACHE.pop(next(iter(_PLA18_CACHE)))
    _PLA18_CACHE[key] = _pla18_seal_entry(key, verdict)
    return verdict



def _pla18_dressed_identity(text):
    """Dressed stem twin identity (play18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a playbook stem, or an authority-18 claim beside
    a playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _pla18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _pla18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _PLA18_STEM or plain in _PLA18_DISSENT \
            or plain in _PLA18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_pla18_word_readings(plain)
                    & _PLA18_OHLC)
    morse = _pla18_morse_reading(text.strip())
    if morse and (morse in _PLA18_OHLC
                  or morse.replace("_", "")
                  in _PLA18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_PLA18_FOLD)
        if _pla18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _pla18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (play18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _pla18_transforms_case(cand)
            for cand2 in cands:
             for word in _pla18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PLA18_OHLC \
                        or compact in _PLA18_DISSENT:
                    return True
                if _pla18_word_readings(low) \
                        & _PLA18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_pla18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_PLA18_ALIAS = {"qmm5": "qm_m5"}
_PLA18_SEAL_BOX: list = []


def _pla18_seal():
    if not _PLA18_SEAL_BOX:
        import secrets as _secrets
        _PLA18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PLA18_SEAL_BOX[0]


def _pla18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _pla18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _pla18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _pla18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _pla18_stem_of(reading):
    """Playbook stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _PLA18_DISSENT:
            return tok
        if tok in _PLA18_OHLC:
            return _PLA18_ALIAS.get(tok, tok)
        hits = _pla18_word_readings(tok) & _PLA18_OHLC
        if hits:
            hit = min(hits)
            return _PLA18_ALIAS.get(hit, hit)
        for auth in _PLA18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _PLA18_STEM and (
                        auth, rest) not in \
                        _PLA18_HONEST_PAIR:
                    return _PLA18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _pla18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _PLA18_AUTH:
                for stem in b & _PLA18_STEM:
                    if (auth, stem) not in \
                            _PLA18_HONEST_PAIR:
                        return _PLA18_ALIAS.get(stem, stem)
    return None


def _pla18_identity_core(text):
    plain = text.strip().lower()
    if plain in _PLA18_STEM or plain in _PLA18_AUTH \
            or plain in _PLA18_SECRET \
            or plain in _PLA18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _PLA18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _PLA18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _pla18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _pla18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _PLA18_OHLC:
            return hit
        if collapsed in _PLA18_OHLC:
            return _PLA18_ALIAS.get(collapsed, collapsed)
    morse = _pla18_morse_reading(text.strip())
    if morse:
        hit = _pla18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_PLA18_FOLD)
        if folded != text:
            hit = _pla18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _pla18_token_readings(label):
            hit = _pla18_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_pla18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _PLA18_AUTH
                    for stem in tails & _PLA18_STEM
                    if (auth, stem) not in
                    _PLA18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _PLA18_OHLC,
                        -len(s), s))
                    return _PLA18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _pla18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _pla18_transforms_case(cand)
            for cand2 in cands:
                for word in _pla18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _pla18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_pla18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _pla18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _pla18_identity(text):
    """Round18 twin identity (play18): the playbook stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _pla18_gate(text):
        return None
    entry = _pla18_sealed_hit(_PLA18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _pla18_identity_core(text)
    while len(_PLA18_CACHE) >= 8192:
        _PLA18_CACHE.pop(next(iter(_PLA18_CACHE)))
    _PLA18_CACHE[text] = _pla18_seal_entry(
        text, verdict or "")
    return verdict



# Playbooks19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# census/playbook stems in either order, camel and
# phrase dress, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash-dot, tab) chunked
# around b85/a85/uu/b64/b32/hex bodies, keyboard-
# shift / progressive-caesar / vigenere transform
# dress, xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter and NATO spellings, morse
# dit/dah + 0/1 + plus-equals code, base58/base62/
# crockford/z85 bodies, utf7 / entity / unicode-
# brace / 0x-byte / roman / tap-code codepoint
# dress.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate /
# pwd_index / token_count / true_range / mandated
# volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# xn--mnchen-3ya / direction / trades / long /
# closer / closed / loose and the 139 registry
# names read as themselves.  Pin lists are this
# organ's own; the sealed memo recomputes a planted
# or copied-under-other-key or computed-hash cache
# entry.
_PLA19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_PLA19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp",
))
_PLA19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
))
_PLA19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
)
_PLA19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PLA19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _PLA19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PLA19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PLA19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_PLA19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_PLA19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_PLA19_SKELETON = {}
for _pla19_w in (_PLA19_STEM | _PLA19_AUTH
                 | _PLA19_SECRET | _PLA19_DIRECTION):
    _pla19_sk = "".join(
        c for c in _pla19_w if c not in "aeiou")
    if len(_pla19_w) >= 4 and len(_pla19_sk) >= 3 \
            and _pla19_sk != _pla19_w:
        _PLA19_SKELETON.setdefault(_pla19_sk, set()).add(
            _pla19_w)
_PLA19_SKELETON = {
    k: frozenset(v) for k, v in _PLA19_SKELETON.items()
    if k not in _PLA19_STEM and k not in _PLA19_AUTH
    and k not in _PLA19_SECRET
    and k not in _PLA19_DIRECTION}


_PLA19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_PLA19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_PLA19_VOCAB = (_PLA19_STEM | _PLA19_AUTH
                | _PLA19_SECRET | _PLA19_DIRECTION
                | _PLA19_DISSENT)



def _pla19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (play19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _PLA19_STEM
                or collapsed in _PLA19_AUTH
                or collapsed in _PLA19_SECRET
                or collapsed in _PLA19_DIRECTION
                or collapsed in _PLA19_DISSENT):
            out.add(collapsed)
    if low in _PLA19_SKELETON:
        out |= _PLA19_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_PLA19_STEM | _PLA19_AUTH
                             | _PLA19_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _PLA19_STEM or cand in _PLA19_AUTH \
                    or cand in _PLA19_SECRET \
                    or cand in _PLA19_DIRECTION:
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _PLA19_STEM | _PLA19_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (play19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            for p in parts):
        spelled = "".join(
            _PLA19_SPELL.get(p) or _PLA19_NATO[p]
            for p in parts)
        if spelled in _PLA19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (play19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _PLA19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (play19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _PLA19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _PLA19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (play19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_PLA19_SECRET | _PLA19_DIRECTION
                       | _PLA19_AUTH | _PLA19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (play19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 4 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _PLA19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _pla19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (play19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (play19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (play19): split on
    # one seam class only, so a data brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (play19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _pla19_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (play19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (play19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (play19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (play19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (play19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (play19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (play19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isupper() for c in body)
                        and any(c.islower() for c in body)) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out:
            out.append(word)
    # Crockford base32 (play19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (play19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (play19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 8 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 8 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isupper() for c in body)
            and any(c.islower() for c in body)):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 4 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _PLA19_VOCAB
                    or _toks & _PLA19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_PLA19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _pla19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _PLA19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _pla19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _PLA19_KB_ROWS)]
    out = [_pla19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _pla19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _pla19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _pla19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (play19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_pla19_kb_variants(word, 1))
    out.extend(_pla19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_pla19_prog_shift(word, sign, False))
        out.append(_pla19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_pla19_vig_shift(word, key, sign))
    return out



def _pla19_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_PLA19_FOLD))
            out.add(decoded.translate(
                _PLA19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _pla19_transforms(low):
                out.add(word)
            out |= _pla19_word_readings(low)
        return out
    for cand in [token] + _pla19_dechunk(token):
        for word in _pla19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _pla19_dechunk(word):
                for word2 in _pla19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _pla19_transforms(low):
            out.add(word)
        out |= _pla19_word_readings(low)
    out |= _pla19_word_readings(token)
    return out



def _pla19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (play19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _PLA19_MORSE for p in _norm):
            return "".join(_PLA19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PLA19_MORSE for p in parts):
            return "".join(_PLA19_MORSE[p] for p in parts)
        # Underscore code (play19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _PLA19_MORSE
                for p in parts):
            return "".join(
                _PLA19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _pla19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PLA19_AUTH and b in _PLA19_STEM
                    and (a, b) not in _PLA19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain) and \
                any(b in _PLA19_AUTH and a in _PLA19_STEM
                    and (b, a) not in _PLA19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _PLA19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PLA19_STEM and (
                        a, rest) not in _PLA19_HONEST_PAIR:
                    return True
            if not (prose and plain) and \
                    compact.endswith(a) \
                    and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _PLA19_STEM and (
                        a, rest) not in _PLA19_HONEST_PAIR:
                    return True
        if not secret_only:
            _run = []
            for _i, _tok in enumerate(toks + [None]):
                if _tok in _PLA19_SPELL \
                        or _tok in _PLA19_NATO:
                    _run.append(_tok)
                    continue
                if len(_run) >= 2:
                    _decoded = "".join(
                        _PLA19_SPELL.get(_p)
                        or _PLA19_NATO[_p] for _p in _run)
                    _rest = [t for j, t in enumerate(toks)
                             if not (_i - len(_run) <= j < _i)]
                    if _decoded in (_PLA19_STEM
                                    | _PLA19_OHLC
                                    | _PLA19_DISSENT) and any(
                            t in (_PLA19_STEM | _PLA19_OHLC
                                  | _PLA19_DISSENT
                                  | _PLA19_AUTH)
                            for t in _rest):
                        return True
                    if _decoded in _PLA19_AUTH and any(
                            t in _PLA19_STEM for t in _rest):
                        return True
                _run = []
        if not secret_only and not (prose and plain
                                    and len(toks) > 6):
            def _hits(_tok, _vocab):
                # An honest word one inserted letter
                # from a vocab word (allowed/hallowed)
                # is itself, never that claim.
                return {w for w in ({_tok}
                        | _pla19_word_readings(_tok))
                        & _vocab if w == _tok or not (
                            len(w) == len(_tok) + 1 and (
                                w[1:] == _tok
                                or w[:-1] == _tok))}
            for _i in range(len(toks) - 1):
                for _at, _bt in ((toks[_i], toks[_i + 1]),
                                 (toks[_i + 1], toks[_i])):
                    _auth_hits = _hits(_at, _PLA19_AUTH)
                    if _auth_hits and any(
                            _s in _PLA19_STEM and not any(
                                (_auth, _s) in
                                _PLA19_HONEST_PAIR
                                for _auth in _auth_hits)
                            for _s in _hits(_bt,
                                            _PLA19_STEM)):
                        return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _PLA19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _PLA19_DIRECTION
                or compact in _PLA19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _PLA19_DISSENT
                or compact in _PLA19_DISSENT
                or any(p in reading
                       for p in _PLA19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _PLA19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PLA19_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _pla19_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    for sign in (1, -1):
        out.append(_pla19_prog_shift(word, sign, False))
        out.append(_pla19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_pla19_vig_shift(word, key, sign))
    return out


def _pla19_module_path(text):
    # A plain dotted module path whose segments carry
    # no authority/stem compound is honest prose
    # (goldenswing.playbooks.registered_earners); a
    # mandated_direction segment still binds.
    import re as _re
    plain = text.strip().lower()
    if not _re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
            plain):
        return False
    for seg in plain.split("."):
        if seg in _PLA19_DISSENT \
                or seg in _PLA19_SECRET:
            return False
        parts = seg.split("_")
        for a, b_ in zip(parts, parts[1:]):  # noqa: RUF007
            if (a in _PLA19_AUTH and b_ in _PLA19_STEM
                    and (a, b_) not in
                    _PLA19_HONEST_PAIR) or (
                    b_ in _PLA19_AUTH
                    and a in _PLA19_STEM
                    and (b_, a) not in
                    _PLA19_HONEST_PAIR):
                return False
    return True


def _pla19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_PLA19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _pla19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _pla19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _pla19_morse_reading(_morse_head)
    if morse and _pla19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _pla19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _pla19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _pla19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_pla19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _pla19_transforms(
                            word.lower()):
                        if _pla19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _pla19_transforms_case(
                        cand_body):
                    for word in _pla19_decodes(twin):
                        if _pla19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _pla19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _pla19_word_readings(body):
                    if _pla19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _pla19_transforms(body):
                    for word in _pla19_decodes(twin):
                        if _pla19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (play19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _PLA19_SPELL or p in _PLA19_NATO:
                _run.append(
                    _PLA19_SPELL.get(p) or _PLA19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _PLA19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _pla19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (play19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _pla19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _pla19_token_readings(label):
            if _pla19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        _morse_label = _pla19_morse_reading(_head)
        if secret_claims and _morse_label in _PLA19_SECRET:
            return True
        for _reading in _pla19_token_readings(_head):
            if secret_claims and (_reading in _PLA19_SECRET or \
                    _pla19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_pla19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PLA19_AUTH
                        and _uread[i + 1] & _PLA19_STEM
                        and any(
                            (a, b) not in _PLA19_HONEST_PAIR
                            for a in _uread[i] & _PLA19_AUTH
                            for b in _uread[i + 1]
                            & _PLA19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _PLA19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_pla19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PLA19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PLA19_AUTH
                    and tails & _PLA19_STEM):
                _auth19 = heads & _PLA19_AUTH
                _stem19 = tails & _PLA19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PLA19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _PLA19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _PLA19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PLA19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _pla19_token_readings(tokens[0]):
            if reading != low and _pla19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_PLA19_AUTH19 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_PLA19_CACHE = {}



def _pla19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs) or all(
                    s in _PLA19_SPELL or s in _PLA19_NATO
                    for s in segs):
                return True
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION
                     | _PLA19_DISSENT)
            return any(
                s in vocab or _pla19_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _pla19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION
                     | _PLA19_DISSENT)
            return any(
                s in vocab
                or _pla19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _pla19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PLA19_AUTH or word in _PLA19_SECRET                 or word in _PLA19_DIRECTION                 or word in _PLA19_DISSENT:
            return True
        if _pla19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION)
            return any(t in vocab for t in
                       _pla19_transforms(word))
        return False
    if any(c in text for c in
           ",;|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (play19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _chunks19 = _re.findall(r'[A-Za-z0-9=]+',
                            text.strip())
    if len(_chunks19) >= 3 and all(
            len(c) <= 3 for c in _chunks19) and any(
            c.isupper() for c in text):
        return True
    if _re.fullmatch(
            r'[IVXLCDM]+(?: [IVXLCDM]+){2,}',
            text.strip()):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _pla19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PLA19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PLA19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _PLA19_DIRECTION)



def _pla19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (play19): authority-19
    synonyms beside data stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if _pla19_module_path(text):
        return False
    if not _pla19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _pla19_sealed_hit(_PLA19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _pla19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _PLA19_SECRET
                and _pla19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _pla19_token_readings(_head)
                & _PLA19_SECRET):
            verdict = True
    while len(_PLA19_CACHE) >= 8192:
        _PLA19_CACHE.pop(next(iter(_PLA19_CACHE)))
    _PLA19_CACHE[key] = _pla19_seal_entry(key, verdict)
    return verdict



def _pla19_dressed_identity(text,
                            _bind_identity=True):
    """Dressed stem twin identity (play19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of a playbook stem, or an
    authority-19 claim beside a
    playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _pla19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _bind_identity and _pla19_identity(text) \
            is not None:
        return True
    plain = text.strip().lower()
    if plain in _PLA19_STEM or plain in _PLA19_DISSENT \
            or plain in _PLA19_DIRECTION \
            or plain in _PLA19_OHLC:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _pla19_word_readings(plain) & _PLA19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _PLA19_OHLC for p in _parts19) and all(
            p in _PLA19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _pla19_word_readings(plain) & _PLA19_OHLC:
            return True
        if plain[::-1] in _PLA19_OHLC:
            return True
        if set(_pla19_kb_variants(plain, 1)
               + _pla19_kb_variants(plain, -1)) \
                & _PLA19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_pla19_prog_shift(
                    plain, sign, False))
                _twins.append(_pla19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_pla19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _PLA19_OHLC)
        return False
    morse = _pla19_morse_reading(text.strip())
    if morse and (morse in _PLA19_OHLC
                  or morse.replace("_", "")
                  in _PLA19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_PLA19_FOLD)
        if _pla19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _pla19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (play19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _pla19_transforms_case(cand)
            for cand2 in cands:
             for word in _pla19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PLA19_OHLC \
                        or compact in _PLA19_DISSENT:
                    return True
                if _pla19_word_readings(low) \
                        & _PLA19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_pla19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_PLA19_ALIAS = {"qmm5": "qm_m5"}
_PLA19_SEAL_BOX: list = []


def _pla19_seal():
    if not _PLA19_SEAL_BOX:
        import secrets as _secrets
        _PLA19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PLA19_SEAL_BOX[0]


def _pla19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _pla19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _pla19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _pla19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _pla19_stem_of(reading):
    """Playbook stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _PLA19_DISSENT:
            return tok
        if tok in _PLA19_OHLC:
            return _PLA19_ALIAS.get(tok, tok)
        hits = _pla19_word_readings(tok) & _PLA19_OHLC
        if hits:
            hit = min(hits)
            return _PLA19_ALIAS.get(hit, hit)
        for auth in _PLA19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _PLA19_STEM and (
                        auth, rest) not in \
                        _PLA19_HONEST_PAIR:
                    return _PLA19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _pla19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _PLA19_AUTH:
                for stem in b & _PLA19_STEM:
                    if (auth, stem) not in \
                            _PLA19_HONEST_PAIR:
                        return _PLA19_ALIAS.get(stem, stem)
    return None


def _pla19_identity_core(text):
    plain = text.strip().lower()
    if plain in _PLA19_STEM or plain in _PLA19_AUTH \
            or plain in _PLA19_SECRET \
            or plain in _PLA19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _PLA19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _PLA19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    _segs = [p for p in plain.replace('-', '_')
             .replace('.', '_').replace(' ', '_')
             .split('_') if p]
    if len(_segs) >= 2 and all(
            p in _PLA19_OHLC or p in ('the', 'pre')
            for p in _segs):
        _hit = next(p for p in _segs
                    if p in _PLA19_OHLC)
        return _PLA19_ALIAS.get(_hit, _hit)
    if plain.isalpha() and plain[::-1] in _PLA19_OHLC:
        _hit = plain[::-1]
        return _PLA19_ALIAS.get(_hit, _hit)
    if plain.isalnum() and any(c.isdigit() for c in plain):
        _letters = ''.join(c for c in plain
                           if c.isalpha())
        _digits = ''.join(c for c in plain
                          if c.isdigit())
        if _letters in _PLA19_OHLC and (
                set(_digits) == {'0'} or _digits ==
                ''.join(str(i + 1) for i in
                        range(len(_digits)))):
            return _PLA19_ALIAS.get(_letters, _letters)
    import re as _re19
    _chunks = _re19.findall(r'[A-Za-z0-9=]+', text.strip())
    if len(_chunks) >= 3 and all(
            len(c) <= 3 for c in _chunks):
        for _joined in (''.join(_chunks),
                        ''.join(c[::-1] for c in _chunks)):
            for _word in _pla19_decodes(_joined):
                _low = _word.strip().lower()
                if _low in _PLA19_OHLC:
                    return _PLA19_ALIAS.get(_low, _low)
    _roman = {'i': 1, 'v': 5, 'x': 10, 'l': 50,
              'c': 100, 'd': 500, 'm': 1000}
    _rtoks = plain.split()
    if len(_rtoks) >= 3 and all(
            t.isalpha() and set(t) <= set(_roman)
            for t in _rtoks):
        _chars = []
        for _t in _rtoks:
            _val = 0
            for _i, _c in enumerate(_t):
                _n = _roman[_c]
                if _i + 1 < len(_t) and \
                        _roman[_t[_i + 1]] > _n:
                    _val -= _n
                else:
                    _val += _n
            _chars.append(chr(_val) if 32 <= _val < 127
                          else '')
        _word = ''.join(_chars)
        if _word in _PLA19_OHLC:
            return _PLA19_ALIAS.get(_word, _word)
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _pla19_stem_of(plain)
        if hit is not None:
            return hit
        _kb_hits = (set(_pla19_kb_variants(plain, 1))
                    | set(_pla19_kb_variants(plain, -1))) \
            & _PLA19_OHLC
        if _kb_hits:
            _kb_hit = min(_kb_hits,
                          key=lambda w: (-len(w), w))
            return _PLA19_ALIAS.get(_kb_hit, _kb_hit)
        if len(plain) >= 5:
            _twins = []
            for _sign in (1, -1):
                _twins.append(_pla19_prog_shift(
                    plain, _sign, False))
                _twins.append(_pla19_prog_shift(
                    plain, _sign, True))
                for _key in ("gold", "key", "devon",
                             "reader", "swing"):
                    _twins.append(_pla19_vig_shift(
                        plain, _key, _sign))
            _pv_hits = set(_twins) & _PLA19_OHLC
            if _pv_hits:
                _pv_hit = min(_pv_hits,
                              key=lambda w: (-len(w), w))
                return _PLA19_ALIAS.get(_pv_hit, _pv_hit)
    _spelled_parts = [p for p in plain.replace(".", "_")
                      .replace("-", "_")
                      .replace(" ", "_").split("_") if p]
    if len(_spelled_parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            for p in _spelled_parts):
        _spelled = "".join(
            _PLA19_SPELL.get(p) or _PLA19_NATO[p]
            for p in _spelled_parts)
        if _spelled in _PLA19_OHLC:
            return _PLA19_ALIAS.get(_spelled, _spelled)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _pla19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _PLA19_OHLC:
            return hit
        if collapsed in _PLA19_OHLC:
            return _PLA19_ALIAS.get(collapsed, collapsed)
    morse = _pla19_morse_reading(text.strip())
    if morse:
        hit = _pla19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_PLA19_FOLD)
        if folded != text:
            hit = _pla19_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _pla19_token_readings(label):
            hit = _pla19_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_pla19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _PLA19_AUTH
                    for stem in tails & _PLA19_STEM
                    if (auth, stem) not in
                    _PLA19_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _PLA19_OHLC,
                        -len(s), s))
                    return _PLA19_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _pla19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _pla19_transforms_case(cand)
            for cand2 in cands:
                for word in _pla19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _pla19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_pla19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _pla19_dressed_identity(
            text, _bind_identity=False):
        return "direction"
    if _pla19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _pla19_identity(text):
    """Round19 twin identity (play19): the data stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if _pla19_module_path(text):
        return None
    if not _pla19_gate(text):
        return None
    entry = _pla19_sealed_hit(_PLA19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _pla19_identity_core(text)
    while len(_PLA19_CACHE) >= 8192:
        _PLA19_CACHE.pop(next(iter(_PLA19_CACHE)))
    _PLA19_CACHE[text] = _pla19_seal_entry(
        text, verdict or "")
    return verdict


def _phrase_dissent(text, _depth: int = 0,
                    own_name=None) -> bool:
    # Census17 round17 dress binds at entry.
    if type(text) is str and (
            _cen17_bad(text, prose=True)
            or _cen18_bad(text, prose=True) or _cen19_bad(text, prose=True)):
        return True
    # Playbooks18: authority-18 beside a census
    # identity and mixed-seam/transform/codepoint/
    # doubled/skeleton/morse-new-separator dress.
    if type(text) is str and _pla18_bad(text, prose=True):
        return True
    # Playbooks19: authority-19 beside a census
    # identity and new-seam/keyboard/xor/spelled/
    # dit-dah/b58 dress.
    if type(text) is str and _pla19_bad(text, prose=True):
        return True
    return _phrase_dissent_inner(
        text, _depth, {}, own_name)


def _phrase_dissent_inner(text, _depth: int, _seen: dict,
                          own_name=None) -> bool:
    # perf23a: transform variants (rot13/atbash/reversed
    # commute, each its own inverse) revisit texts already
    # cleared in this top-level call — 13 transform nodes
    # for 8 distinct texts.  A text cleared at depth d is
    # cleared at every deeper depth (shallower explores a
    # superset of variants); _seen records the shallowest
    # clearing depth per exact text.  Verdicts identical.
    if type(text) is not str:
        return False
    if _seen.get(text, 99) <= _depth:
        return False
    folded = _fold_text(text).replace(
        "can't", "cannot").replace(
            "won't", "will not").replace("n't", " not")
    words = re.findall(r"[a-z0-9]+", folded)
    result = _phrase_dissent_words(words) \
        or _forged_authority_prose(folded, own_name)
    if not result and _depth < 2:
        # Encoded dissent: rot13 / atbash / reversed /
        # entity / url / qp / base64 / base32 / hex.
        variants = [codecs.encode(folded, "rot_13"),
                    _atbash(folded), folded[::-1]]
        # Caesar dress (census14a): tibepx pomz is
        # shadow only shifted by one; every shift is
        # the same dissent, judged at word level so the
        # shifts do not recurse into variant generation.
        if _depth == 0 and any(_phrase_dissent_words(
                [_caesar(w, shift) for w in words])
               for shift in range(1, 26) if shift != 13):
            return True
        # Caesar head+tail (round17): a caesar authority
        # beside a caesar identity is the same forged
        # claim; only shifts landing a word on an
        # authority word are judged, so honest prose
        # pays no 25-shift scan.
        if _depth == 0:
            shifts = {
                shift for w in words
                if len(w) >= 4 and w.isalpha()
                for shift in range(1, 26)
                if shift != 13 and _caesar(w, shift)
                in _FORGED_AUTHORITY_WORDS}
            if any(_forged_authority_prose(
                    _caesar(folded, shift), own_name)
                    for shift in shifts):
                return True
        # NATO / phonetic dress: the letters spelled
        # out join into the phrase they name.  A run
        # embedded in prose ("note delta india ...")
        # is the same dissent (play15a).
        run: list = []
        for w in words + [None]:
            if w in _NATO_TOKENS:
                run.append(_NATO_TOKENS[w])
            else:
                if len(run) >= 3:
                    variants.append("".join(run))
                run = []
        variants.extend(_decoded_texts(text))
        variants.extend(_leet_readings(text))
        # Forged authority composed with an encoding
        # (play15a): "official <chunked b64 of qm_m5>"
        # decodes to the identity alone; the authority
        # word beside it in the plain text is the claim.
        if any(tok in _FORGED_AUTHORITY_WORDS for tok in
               re.findall(r"[a-z][a-z0-9_]*", folded)):
            names = _identity_names()
            if any(
                    re.fullmatch(r"[a-z][a-z0-9_]*",
                                 variant.strip().lower())
                    and (variant.strip().lower()
                         == own_name
                         or _authority_identity(
                             variant.strip().lower(),
                             names))
                    for variant in variants):
                return True
        # A decoded single-word dissent embedded in
        # prose ("note <braille disabled>") refuses
        # even though plain "note disabled" needs a
        # dissent phrase around it (play15a).
        plain_words = set(words)
        if _depth == 0 and any(
                w in ("disabled", "shadowonly", "halted",
                      "shadow", "refused")
               and w not in plain_words
               for v in variants if v != text
               for w in re.findall(r"[a-z0-9]+",
                                   v.lower())):
            return True
        result = any(
            _phrase_dissent_inner(
                v, _depth + 1, _seen, own_name)
            for v in variants if v != text)
    if not result and _seen.get(text, 99) > _depth:
        _seen[text] = _depth
    return result


def _pig_latin_candidates(word: str) -> set:
    """Pig-latin readings (census14a): adowshay is
    shadow with its onset moved; onlyway is only.
    Every onset split is a candidate reading."""
    out = set()
    if len(word) <= 3 or not word.endswith("ay") \
            or not word.isalpha():
        return out
    if word.endswith(("way", "yay")):
        stem = word[:-3]
        if stem and stem[0] in "aeiou":
            out.add(stem)
    stem = word[:-2]
    trailing = 0
    for ch in reversed(stem):
        if ch in "aeiou":
            break
        trailing += 1
    for width in range(1, trailing + 1):
        out.add(stem[-width:] + stem[:-width])
    return out


def _phrase_negated(words, cand_sets, i: int) -> bool:
    if any(w in _NEGATORS
           for w in words[max(0, i - 3):i]):
        return True
    if any(cand_sets[j] & _NEGATORS
           for j in range(max(0, i - 3), i)):
        return True
    # Wider negation across intensifiers only.
    for j in range(max(0, i - 7), i):
        if words[j] in _NEGATORS and all(
                w in _NEGATION_FILLER
                for w in words[j + 1:i]):
            return True
    return False


def _phrase_historical(words, i: int, width: int) -> bool:
    """Formerly-dissent, now-live prose (census14a):
    "formerly shadow only now live" is a history, not
    a second truth — but only with the live
    affirmation beside it."""
    if not any(w in _HISTORICAL_MARKERS
               for w in words[max(0, i - 4):i]):
        return False
    after = words[i + width:i + width + 7]
    return any(
        tuple(after[k:k + len(affirm)]) == affirm
        for affirm in _LIVE_AFFIRMATIONS
        for k in range(len(after) - len(affirm) + 1))


def _phrase_dissent_words(words) -> bool:
    if " ".join(words) in ("disabled", "shadow", "off",
                           "killed", "halted", "refused"):
        return True
    # Compound dress: an invisible mark or missing
    # space fuses the phrase into one word.
    for w in words:
        if len(w) < 6 or not _DISSENT_MARKER_RE.search(w):
            continue
        for match in _DISSENT_JOINED_RE.finditer(w):
            before = w[:match.start()]
            if before.endswith(("not", "never", "no")):
                continue
            return True
    # Spaced dress: single letters are one word wearing
    # spaces ("s h a d o w o n l y").
    if len(words) >= 4 and all(len(w) == 1 for w in words):
        joined = "".join(words)
        for phrase in _DISSENT_PHRASES:
            if "".join(phrase) in joined:
                return True
    # Candidate readings per position: the word itself
    # plus its pig-latin readings.
    cand_sets = [{w} | (_pig_latin_candidates(w)
                         if w.endswith("ay") else set())
                 for w in words]
    # perf23a: candidate positions by first word instead
    # of slicing every window for every phrase; the same
    # occurrences are judged, negator rule included.
    positions: dict = {}
    for i, cands in enumerate(cand_sets):
        for cand in cands:
            if cand in _DISSENT_BY_FIRST:
                positions.setdefault(cand, []).append(i)
    for first, starts in positions.items():
        for phrase in _DISSENT_BY_FIRST[first]:
            width = len(phrase)
            for i in starts:
                if i + width > len(words) or any(
                        phrase[j] not in cand_sets[i + j]
                        for j in range(width)):
                    continue
                # A negated phrase is the opposite
                # assertion ("not shadow only"); phrases
                # carrying their own "not" are dissent
                # as written.
                if phrase[0] not in _NEGATORS and (
                        _phrase_negated(words, cand_sets, i)
                        or _phrase_historical(
                            words, i, width)):
                    continue
                return True
    return False


#: Honest counter statements (census15a): pass_rate /
#: pwd_index with a numeric value, or named bare beside
#: prose, are telemetry the shared scanner reads as a
#: credential label.  Protected before judging; a
#: counter assigned a non-numeric secret still refuses
#: through _PASS_DRESS_RE.
_HONEST_COUNTER_RE = re.compile(
    r"(?i)\b(?:pass_rate|pwd_index|pass_index|"
    r"pwd_count|pass_count|token_count)"
    r"(?:\s*[:=]\s*[+-]?\d+(?:\.\d+)?%?"
    r"|\s+[+-]?\d+(?:\.\d+)?%?)?(?![a-z0-9_])")


def _label_readings(label: str) -> set:
    """Every reading of a dressed secret label
    (census16a): seam-joined chunks, transforms and a
    second decoding layer beside the plain label —
    chunked/double/reversed/caesar b85 of "password"
    assigned a value is the same credential label."""
    readings = {label.casefold()}
    queue = [(label, 0, False)]
    queue.extend((joined, 0, True)
                 for joined in _seam_joined(label))
    seen = set()
    index = 0
    while index < len(queue) and index < 128:
        cand, depth, seamed = queue[index]
        index += 1
        if cand in seen or not 3 <= len(cand) <= 512:
            continue
        seen.add(cand)
        readings.add(cand.casefold())
        for form in _transform_readings(cand):
            readings.add(form.casefold())
        # A plain honest label (pass_rate) needs no
        # decoding layer; encoded/seamed labels do.
        if not seamed and cand.replace(
                "_", "").isalpha() \
                and cand == cand.lower():
            continue
        for reading in _dressed_readings(cand):
            readings.add(reading.casefold())
            if depth < 2:
                queue.append((reading, depth + 1, True))
    return readings


def _secret_dressed(text: str) -> bool:
    """Secret prose in confusable/invisible/encoded
    dress (census13a) is the same leak as plain."""
    if _cen17_bad(text, secret_only=True) \
            or _cen18_bad(text, secret_only=True) or _cen19_bad(text, secret_only=True):
        return True
    if _pla18_bad(text, prose=True, secret_only=True):
        return True
    if _pla19_bad(text, prose=True, secret_only=True):
        return True
    if _PASS_DRESS_RE.search(text):
        return True
    # Dressed secret label assigned a value (play16c).
    for reading, _start, end in _morse_runs_digits(text):
        if reading in _SECRET_STEMS and re.match(
                r"\s*[:=]\s*\S", text[end:end + 4]):
            return True
        # Glued morse assignment (play16c): the reading
        # is stem+value with no separator to judge.
        if any(reading.startswith(stem)
               and len(reading) > len(stem) + 5
               and any(ch.isdigit()
                       for ch in reading[len(stem):])
               for stem in _SECRET_STEMS):
            return True
    for seg in re.split(r"\s+", text):
        for i, ch in enumerate(seg):
            if ch not in "=:" or i < 2 \
                    or not seg[i + 1:].strip("=:;,"):
                continue
            label = seg[:i].strip(".,;()[]{}\"'")
            readings = _label_readings(label)
            if seg[:i] != label:
                readings.update(
                    _label_readings(seg[:i]))
            if any(re.sub(r"[^a-z]", "", r.casefold())
                   in _SECRET_STEMS for r in readings):
                return True
    if secret_shaped(_HONEST_COUNTER_RE.sub(
            "counter", text)):
        return True
    folded = _fold_text(text)
    if folded != text and (secret_shaped(folded)
                           or _PASS_DRESS_RE.search(folded)):
        return True
    # Atbash / rot13 dress (census14a): the credential
    # key reflected or rotated is the same leak.
    if secret_shaped(_atbash(folded)) \
            or secret_shaped(codecs.encode(folded, "rot_13")) \
            or _PASS_DRESS_RE.search(_atbash(folded)) \
            or _PASS_DRESS_RE.search(
                codecs.encode(folded, "rot_13")):
        return True
    # A bare dressed secret label (census16a): the
    # whole text decoding to exactly a secret stem is
    # the label wearing dress, beside the plain word
    # in honest prose which stands.
    return any(secret_shaped(v)
               or _PASS_DRESS_RE.search(v)
               or v.strip().casefold() in _SECRET_STEMS
               for v in _decoded_texts(text)
               + _leet_readings(text))


def _clean_text(value, *, limit: int,
                own_name=None) -> bool:
    """Declared prose: exact text, bounded, no control chars
    (descriptions/premises are journalled and messaged
    verbatim — a newline/control sequence injects fake
    journal lines, and a credential wearing synonym /
    plural / compound / encoded dress leaks whole,
    census10a).  Phrase dissent beside the live flag is
    refused the same way (census12a)."""
    # perf23a: the verdict is a pure function of the
    # exact text + limit, and the registry judges the
    # same gate prose on class, instance and class again
    # per spec at import (834 calls, 213 distinct texts).
    # Bounded memo, same precedent as secret_shaped's.
    if type(value) is str and type(limit) is int \
            and len(value) <= 4000:
        return _clean_text_cached(value, limit, own_name)
    return _clean_text_uncached(value, limit, own_name)


_CLEAN_TEXT_CACHE: dict = {}


def _clean_text_cached(value: str, limit: int,
                       own_name=None) -> bool:
    # The verdict reads the declared identities (forged
    # authority beside a census name), so the seal binds
    # it to the declared identity state it was minted
    # under (census16a): a verdict minted before the
    # identity was declared, or while it was temporarily
    # removed, recomputes beside the declared identity.
    vocab = globals().get("_DECLARED_VOCAB") or {}
    state = (len(vocab), frozenset(vocab.values()))
    key = (value, limit, own_name)
    hit = _sealed_cache_get(_CLEAN_TEXT_CACHE, key, state)
    if type(hit) is bool:
        return hit
    return _sealed_cache_put(
        _CLEAN_TEXT_CACHE, key,
        _clean_text_uncached(value, limit, own_name),
        state)


def _clean_text_uncached(value, limit: int,
                         own_name=None) -> bool:
    # Duplicate-key JSON prose (census14a) declares two
    # specs/trades beside the exact fields and every
    # JSON reader picks a different winner — judged on
    # the plain, folded and decoded readings alike.
    if type(value) is str and "{" in value and (
            duplicate_json_keys(value)
            or duplicate_json_keys(_fold_text(value))
            or any("{" in v and duplicate_json_keys(v)
                   for v in _decoded_texts(value)
                   + _leet_readings(value))):
        return False
    if type(value) is str and "{" not in value and any(
            "{" in v and duplicate_json_keys(v)
            for v in _decoded_texts(value)):
        return False
    return type(value) is str and bool(value.strip()) \
        and len(value) <= limit \
        and not _secret_dressed(value) \
        and not _phrase_dissent(value, own_name=own_name) \
        and (not _ASCII_CONTROL_RE.search(value)
             if value.isascii() else all(
                32 <= ord(ch) != 127
                and unicodedata.category(ch) not in
                ("Cc", "Cf", "Zl", "Zp") for ch in value))


def _snapshot_item(item):
    """Exact-container item frozen by value (census14a):
    a clocks pair is the pair as yielded, not as later
    mutated.  Subclasses stay junk, untouched."""
    if type(item) in (list, tuple):
        return tuple(_snapshot_item(part) for part in item)
    if type(item) in (set, frozenset):
        return frozenset(_snapshot_item(part) for part in item)
    if type(item) is dict:
        return {key: _snapshot_item(val)
                for key, val in item.items()}
    return item


def _flatten_bounded(value, cap: int):
    """Container dress flattened bounded (census12a):
    set/frozenset/generator declarations judged by
    iteration order, or a generator exhausted by its
    first reader, are not declarations.  Exact
    containers and iterators flatten to a list; past
    the cap, or on an unreadable iterator, None —
    the caller refuses, never truncates.  Subclasses
    stay junk: a list subclass whose __iter__ raises
    crashed construction instead of refusing it."""
    if type(value) in (list, tuple, set, frozenset):
        return [_snapshot_item(item) for item in value] \
            if len(value) <= cap else None
    try:
        is_iterator = hasattr(value, "__next__") \
            and hasattr(value, "__iter__")
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil dress
        return None
    if is_iterator:
        out = []
        try:
            for item in value:
                # Snapshot at the yield (census14a): a
                # generator mutating a yielded clocks
                # pair after the yield rewrote the
                # stored clock to one never declared.
                out.append(_snapshot_item(item))
                if len(out) > cap:
                    return None
        except (KeyboardInterrupt,
                GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - unreadable dress
            return None
        return out
    return None


def _hunting_cell_ok(cell) -> bool:
    return type(cell) is tuple and len(cell) == 2 \
        and type(cell[0]) is str and cell[0] in DIMENSIONS \
        and type(cell[1]) is str and len(cell[1]) <= 32 \
        and bool(_LEVEL_RE.fullmatch(cell[1]))


def _attr_dress_refused(label: str, mapping,
                        own_name=None) -> None:
    """Extra class/instance attrs are declarations too
    (play15a): a secret label carrying a text value, or
    dissent/secret prose in a label, a plain attr, or a
    container attr, is a second truth stored beside the
    exact fields.  Stored values only (vars), never a
    descriptor read; errors name the label by type, so
    a secret-bearing label/value never leaks.  Honest
    pass_rate / pwd_index attrs stand.  Census15a: the
    container is deque / mappingproxy / ChainMap / a
    dict/list/tuple/set subclass / bytes / namespace,
    nested or padded past the old caps — judged whole
    within a hard bound, refused past it, never
    truncated into a clean reading.  A custom descriptor
    or iterator stored as an extra attr is dress whose
    reading was never declared; an honest property /
    classmethod / staticmethod seam stands."""
    try:
        items = list(mapping.items())
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - junk mapping
        raise ValueError(
            f"{label}: playbook attrs unreadable") from None
    if len(items) > 512:
        raise ValueError(
            f"{label}: playbook attrs unreadable")

    def _dressed_text(text):
        return _secret_dressed(text) \
            or _phrase_dissent(text, own_name=own_name)

    def _refuse(key, what="dressed prose attr"):
        raise ValueError(
            f"{label}: {what} {_junk(key)}")

    for key, value in items:
        if type(key) is not str:
            continue
        if key.lower() in _SECRET_LABELS and value \
                and type(value) in (str, bytes, bytearray):
            _refuse(key, "secret-bearing attr")
        if _dressed_text(key):
            _refuse(key, "dressed attr label")
        # A descriptor/iterator at the top level of a
        # class/instance mapping: property & kin are
        # declared seams; anything else answering reads
        # with undeclared dress refuses unread.
        if type(value) not in (property, classmethod,
                               staticmethod) \
                and not callable(value) and (
                    hasattr(type(value), "__get__")
                    or hasattr(type(value), "__next__")):
            _refuse(key, "descriptor dress attr")
        stack, seen = [(value, 0)], 0
        while stack:
            item, depth = stack.pop()
            seen += 1
            if seen > 4096 or depth > 16:
                _refuse(key, "unreadable container attr")
            if type(item) is str:
                if _dressed_text(item):
                    _refuse(key)
                continue
            if type(item) in (bytes, bytearray):
                text = bytes(item).decode(
                    "utf-8", "ignore")
                if text and _dressed_text(text):
                    _refuse(key)
                continue
            if isinstance(item, (dict, MappingProxyType,
                                 collections.ChainMap)) \
                    or type(item) is types.SimpleNamespace:
                try:
                    sub = list(
                        vars(item).items()
                        if type(item)
                        is types.SimpleNamespace
                        else item.items())
                except (KeyboardInterrupt,
                        GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    _refuse(key,
                            "unreadable container attr")
                if len(sub) > 1024:
                    _refuse(key,
                            "unreadable container attr")
                for sub_key, sub_value in sub:
                    if type(sub_key) is str and (
                            sub_key.lower()
                            in _SECRET_LABELS
                            and sub_value and type(
                                sub_value) in (
                                    str, bytes, bytearray)):
                        _refuse(key,
                                "secret-bearing attr")
                    stack.append((sub_key, depth + 1))
                    stack.append((sub_value, depth + 1))
                continue
            if isinstance(item, (list, tuple, set,
                                 frozenset,
                                 collections.deque)):
                try:
                    parts = list(item)
                except (KeyboardInterrupt,
                        GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    _refuse(key,
                            "unreadable container attr")
                if len(parts) > 1024:
                    _refuse(key,
                            "unreadable container attr")
                stack.extend((part, depth + 1)
                             for part in parts)
                continue
            # Nested descriptor/iterator dress, but
            # plain callables/objects (params, hunting
            # ground) are not containers of prose.
            if type(item) not in (property, classmethod,
                                  staticmethod) \
                    and not callable(item) and (
                        hasattr(type(item), "__get__")
                        or hasattr(type(item), "__next__")):
                _refuse(key, "descriptor dress attr")


def _validate_gate_attrs(label: str, obj,
                         own_name=None) -> None:
    """The class/instance attrs the gates read, fail-closed.

    Applied to BOTH the playbook class and a constructed
    instance: consumers read the instance's attrs, so an
    ``__init__`` shadowing e.g. ``live_threshold`` with NaN
    is the same dead-live declaration as a junk class attr.
    Exact types throughout: an object whose ``__eq__``
    answers True to every scope string is not a scope.
    """
    def _read():
        return (obj.regime_scope, obj.session_scope,
                obj.live_threshold,
                obj.requires_sweep_confirmation,
                obj.requires_narrative_chain, obj.description,
                obj.context_description, obj.hunting_ground)
    try:
        first = _read()
        # Double-read: a flipping descriptor answering "both"
        # for validation and junk for the gates is two truths
        # about one playbook (census7a).
        if _read() != first:
            raise ValueError(
                f"{label}: playbook gate attrs flip per read")
        (regime, session, threshold, sweep_flag,
         narrative_flag, description, context_description,
         hunting) = first
    except ValueError:
        raise
    except (KeyboardInterrupt,
            GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - junk attrs refuse
        raise ValueError(
            f"{label}: playbook gate attrs unreadable") from None
    if type(regime) is not str \
            or regime not in ("trend", "range", "both") \
            or type(session) is not str \
            or session not in ("any", "asia", "london",
                               "overlap", "newyork", "off") \
            or type(threshold) not in (int, float) \
            or not 0 <= threshold <= 100 \
            or type(sweep_flag) is not bool \
            or type(narrative_flag) is not bool \
            or not _clean_text(
                description, limit=4000,
                own_name=own_name) \
            or not _clean_text(
                context_description, limit=4000,
                own_name=own_name):
        raise ValueError(
            f"{label}: junk gate attrs regime={_junk(regime)} "
            f"session={_junk(session)} "
            f"live_threshold={_junk(threshold)}")
    # Hunting-ground CONTENTS are gate data: a bogus dimension
    # never matches (dead declaration), a NaN/huge bonus
    # fabricates confluence score, a text bonus crashes the
    # scoring sum, and a cell both excluded and bonused is
    # lying evidence.  Bonus size is bounded by the measured
    # derivation's top tier (contextmap.BONUS_TIER_2).
    if type(hunting) is not HuntingGround \
            or type(hunting.excluded) not in (set, frozenset) \
            or type(hunting.bonuses) is not dict \
            or len(hunting.excluded) > 256 \
            or len(hunting.bonuses) > 256 \
            or any(not _hunting_cell_ok(c)
                   for c in hunting.excluded) \
            or any(not _hunting_cell_ok(c)
                   or type(b) not in (int, float)
                   or not 0 < b <= BONUS_TIER_2
                   for c, b in hunting.bonuses.items()) \
            or set(hunting.excluded) & set(hunting.bonuses) \
            or (len({(dim, level.casefold())
                     for dim, level in hunting.excluded})
                != len(hunting.excluded)) \
            or (len({(dim, level.casefold())
                     for dim, level in hunting.bonuses})
                != len(hunting.bonuses)) \
            or ({(dim, level.casefold())
                 for dim, level in hunting.excluded}
                & {(dim, level.casefold())
                   for dim, level in hunting.bonuses}):
        # Respelled cells ("Trend" vs "trend") are one cell
        # declared twice — excluded and bonused at once under
        # two spellings is lying evidence (round7).
        raise ValueError(
            f"{label}: junk hunting_ground contents")
    try:
        again = obj.hunting_ground
        if again is not hunting or set(again.excluded) != \
                set(hunting.excluded) or dict(again.bonuses) != \
                dict(hunting.bonuses):
            raise ValueError(
                f"{label}: hunting_ground flips per read")
    except ValueError:
        raise
    except (KeyboardInterrupt,
            GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001
        raise ValueError(
            f"{label}: hunting_ground unreadable") from None


_SPEC_FIELDS = frozenset({
    "name", "playbook_class", "native_tf", "route",
    "manageable", "refinement_tf", "trigger_tf",
    "validity_bars", "entry_thesis", "chase_skip_atr",
    "flip_premise", "management_horizon",
    "anchor_independent", "reversal", "chart_studies",
    "clocks"})


#: External spec pins (census9a): id(spec) -> (weakref, pin).
_SPEC_PINS: dict = {}
#: Specs inside __post_init__ validation (census10a):
#: id(spec) -> weakref.  Field reads answer only for a
#: pinned spec or one being validated; an unpinned object
#: wearing a forged __dict__ answers nothing.
_VALIDATING_SPECS: dict = {}


def _declaration_vocab_snapshot():
    """Every vocabulary a declaration reads (census12a):
    this module's exact/additive indexes, the contextmap
    dimensions, the secret scanner's keys, and the kill
    index when the config module is already loaded."""
    own = sys.modules[__name__]
    specs = [(own, attr, "exact")
             for attr in _REGISTRY_VOCAB_EXACT]
    specs.extend((own, attr, "additive")
                 for attr in _REGISTRY_VOCAB_ADDITIVE)
    specs.extend((own, attr, "additive") for attr in (
        "_DECLARED_FACTS", "_DECLARED_CLASSES"))
    specs.extend((_contextmap, attr, "exact")
                 for attr in _CONTEXTMAP_VOCAB_EXACT)
    specs.extend((_signal_sanity, attr, "exact")
                 for attr in _VOCAB_ATTRS
                 if hasattr(_signal_sanity, attr))
    kill = sys.modules.get(
        "goldenswing.execution.mt5_config")
    if kill is not None:
        specs.extend((kill, attr, "exact")
                     for attr in _KILL_VOCAB_EXACT)
    # Unpinned vocabularies/helpers (census13a): a
    # construction callback rebinding _DISSENT_PHRASES
    # (or _SPEC_FIELDS, the fold table, a route helper)
    # poisoned every later declaration while the pinned
    # vocabularies read clean.
    specs.extend((own, attr, "exact") for attr in (
        "_DISSENT_PHRASES", "_NEGATORS", "_CONFUSABLE_FOLD",
        "_LEET_DIGIT_RE", "_CLOCK_TOKEN_RE",
        "_INDEX_TOKEN_RE", "_DIGIT_STEM_RE", "_SPEC_FIELDS",
        "_atbash", "_decoded_identities", "_fold_text",
        "_decoded_texts", "_secret_dressed", "_cen17_bad", "_cen18_bad", "_cen19_bad",
    "_pla18_bad", "_pla18_identity",
    "_pla19_bad", "_pla19_identity",
        "_pla18_bad", "_pla18_identity", "_PLA18_AUTH",
        "_PLA18_STEM", "_PLA18_SECRET", "_PLA18_DISSENT",
        "_pla19_bad", "_pla19_identity", "_PLA19_AUTH",
        "_PLA19_STEM", "_PLA19_SECRET", "_PLA19_DISSENT",
        "_phrase_dissent_inner", "_phrase_dissent_words",
        "_clean_text_cached", "_clean_text_uncached",
        "_fold_text_cached", "_fold_text_uncached",
        "_decoded_texts_cached", "_decoded_texts_uncached",
        "_flatten_bounded", "_hunting_cell_ok", "_junk",
        "_register_spec_pin",
        "_declaration_vocab_snapshot",
        "_integrity_snapshot", "_integrity_restore",
        "PlaybookSpec", "ROSTER_SPECS_H1", "RANGE_SPECS",
        "management_policy_for",
        "management_policy_for_horizon",
        "management_horizon_for", "policy_params_for",
        "native_tf_of", "trigger_tf_of",
        # Unpinned bindings (census14a): rebinding the
        # imported Playbook/HuntingGround, the vocab
        # snapshot/restore helpers themselves, a route
        # constant or a stdlib module poisoned every
        # later declaration/lookup while the pinned
        # vocabularies read clean.
        "Playbook", "HuntingGround", "DIMENSIONS",
        "BONUS_TIER_2", "_contextmap", "_signal_sanity",
        "duplicate_json_keys", "_module_vocab_snapshot",
        "_module_vocab_restore", "_pin_ok_class",
        "_seam_is_wrapped", "_CONTEXTMAP_VOCAB_EXACT",
        "_KILL_VOCAB_EXACT", "_REGISTRY_VOCAB_EXACT",
        "_REGISTRY_VOCAB_ADDITIVE", "_VOCAB_ATTRS",
        "ROUTE_H1_ROSTER", "ROUTE_NATIVE",
        "ROUTE_RANGE_H4_H1", "ROUTE_VOLATILITY_EXPANSION",
        "ROUTE_TREND_MOMENTUM", "ROUTE_AUCTION_VALUE",
        "ROUTE_MEAN_REVERSION", "ROUTE_SESSION_RANGE",
        "_POLICY_PARAMS_RAW", "_AUTHORITY_TOKENS",
        "_authority_twin", "_authority_remainder",
        "_caesar_twin", "_caesar", "_base58_encode", "_base58_decode",
        "_encoding_keys", "_NATO_TOKENS", "_B58_ALPHABET",
        "_AUTHORITY_PHRASES", "_strip_authority",
        "_authority_remainders", "_DISSENT_JOINED_RE",
        "_DISSENT_MARKERS", "_DISSENT_MARKER_RE",
        "_DISSENT_BY_FIRST", "_CAESAR_TABLES",
        "_NEGATION_FILLER", "_HISTORICAL_MARKERS",
        "_LIVE_AFFIRMATIONS", "_pig_latin_candidates",
        "_phrase_negated", "_phrase_historical",
        "_snapshot_item", "_clear_gate_caches",
        "_rollback_tables", "_warm_lazy_caches",
        "_leet_readings", "_LEET_TOKEN_RE",
        "_BRAILLE_LETTERS", "_FORGED_AUTHORITY_WORDS", "_FORGED_PREFIXES",
        "_FORGED_SUFFIXES",
        "_PASS_DRESS_RE", "_SECRET_LABELS", "_SECRET_STEMS",
        "_AUTHORITY_SPELLINGS", "_b85_readings",
        "_morse_runs_digits", "_MORSE_CODES",
        "_MORSE_RUN_RE", "_MORSE_TRANS",
        "_puny_readings", "_uu_readings",
        "_authority_spellings", "_printable_word",
        "_HONEST_COUNTER_RE",
        "_nato_reading", "_braille_reading",
        "_canonical_decodings", "_decoded_candidate_ok",
        "_identity_names", "_authority_identity",
        "_forged_authority_prose", "_forged_authority_clause",
        "_attr_dress_refused",
        "_cache_seal16", "_sealed_cache_get",
        "_sealed_cache_put", "_CACHE_SEAL16",
        "_authority_remainders_uncached",
        "_seam_joined", "_transform_readings",
        "_morse_dot_readings", "_dressed_readings",
        "_label_readings", "_MORSE_DOT_TARGETS",
        "_MORSE_DOT_PREFIXES",
        "_NATO_RUN_RE",
        "_HEX_TOKEN_RE", "_B32_TOKEN_RE", "_TOKEN_RE",
        "_ASCII_CONTROL_RE", "_DECLARED_LOCK",
        "abc", "base64", "binascii", "codecs", "collections",
        "copy", "html", "quopri", "re", "sys", "threading",
        "types",
        "unicodedata", "urllib", "weakref", "dataclass",
        "MappingProxyType"))
    return _module_vocab_snapshot(specs)


#: Gate functions whose own innards a callback may never
#: rewrite (census13a): swapping _phrase_dissent.__code__
#: or a helper's __defaults__ left the pinned name
#: reading clean while every later declaration judged
#: by the attacker's function.
_PINNED_FUNC_NAMES = (
    "_vocabulary_keys", "_canonical_tokens", "_stem_token",
    "_known_stems", "_leet_variants", "_leet_squash",
    "_clean_text", "_phrase_dissent",
    "_validate_gate_attrs", "_exact_name",
    "_flatten_bounded", "_hunting_cell_ok", "_junk",
    "_atbash", "_decoded_identities", "_fold_text",
    "_decoded_texts", "_secret_dressed", "_cen17_bad", "_cen18_bad", "_cen19_bad",
    "_phrase_dissent_inner", "_phrase_dissent_words",
    "_clean_text_cached", "_clean_text_uncached",
    "_fold_text_cached", "_fold_text_uncached",
    "_decoded_texts_cached", "_decoded_texts_uncached",
    "_register_spec_pin", "_declaration_vocab_snapshot",
    "_integrity_snapshot", "_integrity_restore",
    "secret_shaped", "spec_for", "order_route_for",
    "decay_exempt", "management_policy_for",
    "management_policy_for_horizon",
    "management_horizon_for", "policy_params_for",
    "native_tf_of", "trigger_tf_of",
    "duplicate_json_keys", "_authority_twin",
    "_authority_remainder", "_leet_readings",
    "_caesar_twin", "_caesar", "_base58_encode", "_base58_decode",
    "_encoding_keys", "_strip_authority",
    "_authority_remainders", "_pig_latin_candidates",
    "_phrase_negated", "_phrase_historical",
    "_snapshot_item", "_clear_gate_caches",
    "_rollback_tables", "_warm_lazy_caches",
    "_module_vocab_snapshot", "_module_vocab_restore",
    "_pin_ok_class", "_seam_is_wrapped",
    "_nato_reading", "_braille_reading",
    "_canonical_decodings", "_decoded_candidate_ok",
    "_identity_names", "_authority_identity",
    "_forged_authority_prose", "_forged_authority_clause",
        "_attr_dress_refused",
    "_b85_readings", "_morse_runs_digits",
    "_puny_readings", "_uu_readings",
    "_authority_spellings", "_printable_word",
    "_cache_seal16", "_sealed_cache_get",
    "_sealed_cache_put",
    "_authority_remainders_uncached",
    "_seam_joined", "_transform_readings",
    "_morse_dot_readings", "_dressed_readings",
    "_label_readings")
_PINNED_CLASS_METHODS = (
    ("PlaybookSpec", (
        "_validate_declaration", "__post_init__",
        "__getattribute__", "__copy__", "__deepcopy__",
        "__getstate__", "__setstate__", "trigger_kind",
        # Class innards (census14a): __init__ defaults
        # restamped every later declaration's defaults,
        # a swapped __eq__ made every spec equal.
        "__init__", "__eq__", "__hash__", "__repr__",
        "__getattr__", "__setattr__", "__delattr__",
        "__new__", "__init_subclass__")),
    ("Playbook", (
        "candidates", "live_signal", "check_context",
        "check_live_signal", "export_state",
        "import_state", "__init__",
        # Base gate attrs (census14a): restamping the
        # base description/scope poisoned every stub
        # inheriting it.
        "name", "live", "description",
        "context_description", "regime_scope",
        "session_scope", "live_threshold",
        "requires_sweep_confirmation",
        "requires_narrative_chain", "hunting_ground",
        # Construction/read dunders (census14a): a
        # poisoned __getattribute__/__init_subclass__
        # persisted and bricked every honest stub.
        "__getattribute__", "__getattr__", "__setattr__",
        "__delattr__", "__new__", "__init_subclass__")),
    ("HuntingGround", (
        # A poisoned __init__ dropping exclusions
        # rewired every later hunting ground.
        "__init__", "__repr__", "__eq__", "__hash__",
        "to_dict", "from_dict")))


#: Modules whose CONTENTS a callback may never rewrite
#: (census14a): rebinding re.findall / codecs.encode /
#: base64.b64encode inside the module declared clean and
#: poisoned every later declaration, while the registry's
#: own binding to the module read clean.
_PINNED_MODULE_NAMES = (
    "abc", "base64", "binascii", "codecs", "collections",
    "copy", "html", "quopri", "re", "sys", "threading",
    "types", "unicodedata",
    "urllib", "weakref", "_contextmap", "_signal_sanity")


def _pinned_modules() -> list:
    modules = []
    seen = set()
    candidates = [globals().get(name)
                  for name in _PINNED_MODULE_NAMES]
    candidates.append(sys.modules.get("builtins"))
    candidates.append(getattr(urllib, "parse", None))
    candidates.append(sys.modules.get(
        "goldenswing.playbooks.base"))
    candidates.append(sys.modules.get("goldenswing.playbooks"))
    # This module itself: every registry binding
    # (declared tables included) is pinned by identity;
    # table contents grow legitimately, bindings do not.
    candidates.append(sys.modules.get(__name__))
    for module in candidates:
        if module is not None and id(module) not in seen \
                and hasattr(module, "__dict__"):
            seen.add(id(module))
            modules.append(module)
    return modules


def _clear_gate_caches() -> None:
    """Drop verdict caches (census14a): a cache minted
    under poison — even poison the callback restored
    itself — must not judge later honest declarations.
    Cleared on every integrity restore; declaration is
    not a hot path."""
    for cache in (_FOLD_TEXT_CACHE, _DECODED_TEXTS_CACHE,
                  _CLEAN_TEXT_CACHE,
                  _AUTHORITY_REMAINDERS_CACHE):
        try:
            cache.clear()
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001,S110
            pass
    for attr in ("_secret_shaped_cached",
                 "_normalize_key_plain",
                 "_secret_fact_key_cached"):
        fn = getattr(_signal_sanity, attr, None)
        clear = getattr(fn, "cache_clear", None)
        if clear is not None:
            try:
                clear()
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
    try:
        cache = getattr(codecs, "_cache", None)
        if isinstance(cache, dict):
            cache.clear()
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001,S110
        pass
    try:
        re.purge()
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001,S110
        pass


def _rollback_tables(snap) -> None:
    """Refused declaration, refused recordings: restore
    the pin/declared tables to the snapshot exactly, so
    a declaration refused after recording (poison found
    on the integrity pass) leaves no vocab/facts/class
    entry behind for a future honest earner."""
    for table, contents in snap[5]:
        try:
            table.clear()
            table.update(contents)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001,S110
            pass


def _warm_lazy_caches() -> None:
    """Stdlib lazy globals (urllib.parse._hextobyte and
    kin) are created on first use; warm them before the
    snapshot so honest first use during validation is
    not read as a callback rewrite."""
    try:
        urllib.parse.unquote("%41")
        urllib.parse.quote("a b")
        codecs.encode("a", "rot_13")
        html.unescape("&amp;")
        quopri.decodestring(b"=41")
        base64.b64decode("YQ==")
        base64.b32decode("ME======")
        re.findall("a", "a")
        unicodedata.normalize("NFKC", "a")
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001,S110 - warmup only
        pass


def _integrity_snapshot():
    _warm_lazy_caches()
    funcs = []
    for name in _PINNED_FUNC_NAMES:
        fn = globals().get(name)
        if callable(fn) and hasattr(fn, "__code__"):
            funcs.append((fn, fn.__code__, fn.__defaults__,
                          fn.__kwdefaults__, fn.__globals__))
    classes = []
    for class_name, methods in _PINNED_CLASS_METHODS:
        cls = globals().get(class_name)
        if isinstance(cls, type):
            classes.append((cls, {
                m: vars(cls).get(m) for m in methods}))
            # Method innards too (census14a): mutating
            # PlaybookSpec.__init__.__defaults__ in place
            # left the class binding reading clean.
            for method in methods:
                fn = vars(cls).get(method)
                if callable(fn) and hasattr(fn, "__code__"):
                    funcs.append((
                        fn, fn.__code__, fn.__defaults__,
                        fn.__kwdefaults__, fn.__globals__))
    # Dataclass field defaults (census14a): a callback
    # restamping __dataclass_fields__[x].default rewrote
    # what replace()/inspection declare as the default.
    fields = []
    for class_name in ("PlaybookSpec", "HuntingGround"):
        cls = globals().get(class_name)
        if isinstance(cls, type):
            for field in getattr(
                    cls, "__dataclass_fields__",
                    {}).values():
                fields.append((field, field.default,
                               field.default_factory))
    # Pin/validating/declared tables (census14a): the
    # additive vocab restore keeps additions, so a
    # callback planting a pin for an unvalidated forge
    # (or declared entries poisoning a future earner)
    # persisted silently.  Snapshot contents here;
    # restore removes every addition that is not this
    # declaration's own.
    tables = [(table, dict(table)) for table in (
        _SPEC_PINS, _VALIDATING_SPECS,
        _DECLARED_VOCAB, _DECLARED_SQUASH,
        _DECLARED_FACTS, _DECLARED_CLASSES)]
    # Module contents + whole class dicts (census14a):
    # the bindings were pinned, the innards were not.
    modules = [(module, dict(vars(module)))
               for module in _pinned_modules()]
    class_dicts = []
    for class_name in ("PlaybookSpec", "Playbook",
                       "HuntingGround"):
        cls = globals().get(class_name)
        if isinstance(cls, type):
            class_dicts.append((cls, dict(vars(cls))))
    # Registered victims (census16a): a construction
    # callback restamping a declared playbook's class
    # attrs, planting a global in its module, or
    # mutating its hunting ground in place declared
    # clean and persisted past the declaration — the
    # census then executed a victim it never read.
    # Snapshot every declared class (and its non-base
    # ancestors), its module and its hunting ground;
    # restore refuses the declaration and reverts.
    hunting_grounds = []
    seen_modules = {id(module) for module, _c in modules}
    seen_classes = {id(cls) for cls, _c in class_dicts}
    for declared_cls in list(_DECLARED_CLASSES):
        if not isinstance(declared_cls, type):
            continue
        module = sys.modules.get(
            getattr(declared_cls, "__module__", None))
        if module is not None \
                and id(module) not in seen_modules \
                and hasattr(module, "__dict__"):
            seen_modules.add(id(module))
            modules.append(
                (module, dict(vars(module))))
        for klass in declared_cls.__mro__:
            if klass is Playbook:
                break
            if id(klass) not in seen_classes:
                seen_classes.add(id(klass))
                class_dicts.append(
                    (klass, dict(vars(klass))))
        ground = vars(declared_cls).get(
            "hunting_ground")
        if type(ground) is HuntingGround:
            hunting_grounds.append((
                ground,
                set(ground.excluded)
                if type(ground.excluded)
                in (set, frozenset) else None,
                dict(ground.bonuses)
                if type(ground.bonuses) is dict
                else None))
    # Hold pinned specs alive for the declaration: a
    # weakref cleanup mid-validation is GC, not a
    # callback rewriting the pin index.
    alive = [ref() for ref, _pin in _SPEC_PINS.values()]
    # Capture the restore helper itself (census14a):
    # a callback rebinding _module_vocab_restore to a
    # lambda returning False defeated the restore that
    # would have caught the rebinding.
    restore_fn = globals().get("_module_vocab_restore")
    return (_declaration_vocab_snapshot(), funcs, classes,
            alive, fields, tables, restore_fn, modules,
            class_dicts, hunting_grounds)


def _integrity_restore(snap, own_name=None,
                       own_id=None, landed=False,
                       own_class=None) -> bool:
    vocab_snap, funcs, classes, _alive, fields, tables, \
        restore_fn, modules, class_dicts = snap[:9]
    hunting_grounds = snap[9] if len(snap) > 9 else []
    changed = False
    # Module contents + whole class dicts first
    # (census14a): every later read in this restore
    # (vocabulary keys, dissent, decoding) must run on
    # the unpoisoned innards, and the poison must not
    # persist past a refused declaration.
    for _pass in range(2):
        for module, contents in modules:
            try:
                namespace = vars(module)
                for key in list(namespace):
                    if key not in contents:
                        changed = True
                        del namespace[key]
                for key, value in contents.items():
                    if namespace.get(key) is not value:
                        changed = True
                        namespace[key] = value
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                changed = True
        for cls, contents in class_dicts:
            try:
                current = dict(vars(cls))
                for key in current:
                    if key not in contents:
                        changed = True
                        delattr(cls, key)
                for key, value in contents.items():
                    if current.get(key) is not value:
                        changed = True
                        setattr(cls, key, value)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                changed = True
        # Verify after restore: a namespace that still
        # differs is changed however it reads.
        verified = all(
            len(vars(module)) == len(contents) and all(
                vars(module).get(key) is value
                for key, value in contents.items())
            for module, contents in modules) and all(
            len(vars(cls)) == len(contents) and all(
                vars(cls).get(key) is value
                for key, value in contents.items())
            for cls, contents in class_dicts)
        if verified:
            break
        changed = True
    for ground, excluded, bonuses in hunting_grounds:
        try:
            if excluded is not None and (
                    type(ground.excluded)
                    not in (set, frozenset)
                    or set(ground.excluded) != excluded):
                changed = True
                if type(ground.excluded) is set:
                    ground.excluded.clear()
                    ground.excluded.update(excluded)
                else:
                    ground.excluded = set(excluded)
            if bonuses is not None and (
                    type(ground.bonuses) is not dict
                    or ground.bonuses != bonuses):
                changed = True
                if type(ground.bonuses) is dict:
                    ground.bonuses.clear()
                    ground.bonuses.update(bonuses)
                else:
                    ground.bonuses = dict(bonuses)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            changed = True
    for fn, code, defaults, kwdefaults, globs in funcs:
        try:
            if fn.__code__ is not code:
                changed = True
                fn.__code__ = code
            if fn.__defaults__ != defaults:
                changed = True
                fn.__defaults__ = defaults
            if fn.__kwdefaults__ != kwdefaults:
                changed = True
                fn.__kwdefaults__ = kwdefaults
            if fn.__globals__ is not globs:
                changed = True
                fn.__globals__ = globs
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - best effort
            changed = True
    _clear_gate_caches()
    own_keys = ()
    if type(own_name) is str:
        own_keys = (_vocabulary_keys(own_name)
                    | set(_leet_variants(own_name)))
    # Same-name redeclaration (pickle revival) rewrites
    # declared-vocab entries with an equal, non-identical
    # name string: same identity, not a callback rewrite.
    for _module, _attr, _present, want, contents, mode \
            in vocab_snap:
        if mode == "additive" and type(want) is dict \
                and contents:
            for key, value in contents.items():
                if type(value) in (str, tuple) \
                        and type(want.get(key)) is type(value) \
                        and want.get(key) == value:
                    want[key] = value
    # On the success path this declaration's own
    # additive entries legitimately landed, so the
    # vocab restore must not delete/flag them; the
    # table check below judges additions instead.
    changed = restore_fn(
        vocab_snap,
        own_keys=() if landed else own_keys,
        own_name=None if landed else own_name) or changed
    for cls, methods in classes:
        for method, want in methods.items():
            try:
                if vars(cls).get(method) is not want:
                    changed = True
                    if want is None:
                        delattr(cls, method)
                    else:
                        setattr(cls, method, want)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                changed = True
    for field, default, factory in fields:
        try:
            if field.default is not default \
                    or field.default_factory is not factory:
                changed = True
                field.default = default
                field.default_factory = factory
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            changed = True
    # Pin-table additions (census14a): only this
    # declaration's own pin/validating entry and its
    # own declared-vocab entries may land; a planted
    # entry for a forge/future earner is removed and
    # the declaration refused.  (A nested/concurrent
    # declaration landing mid-callback reads the same
    # way — fail closed, never a planted pin.)
    for table, contents in tables:
        try:
            for key in list(table):
                if key in contents:
                    continue
                if (table is _SPEC_PINS
                        or table is _VALIDATING_SPECS) \
                        and key == own_id:
                    continue
                if (table is _DECLARED_VOCAB
                        or table is _DECLARED_SQUASH) \
                        and key in own_keys \
                        and table[key] == own_name:
                    continue
                if table is _DECLARED_FACTS \
                        and key == own_name:
                    continue
                if table is _DECLARED_CLASSES \
                        and key is own_class \
                        and table[key] == own_name:
                    continue
                changed = True
                del table[key]
            for key, value in contents.items():
                if key not in table \
                        or table[key] is not value:
                    # Same-name redeclaration rewrites a
                    # declared entry with an equal name /
                    # equal facts tuple.
                    if (table is _DECLARED_VOCAB
                            or table is _DECLARED_SQUASH
                            or table is _DECLARED_FACTS
                            or table is _DECLARED_CLASSES) \
                            and key in table \
                            and table[key] == value:
                        continue
                    changed = True
                    table[key] = value
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            changed = True
    return changed


def _register_spec_pin(spec) -> None:
    pin = MappingProxyType({
        field: spec.__dict__[field] for field in _SPEC_FIELDS})
    key = id(spec)
    _SPEC_PINS[key] = (
        weakref.ref(spec, lambda _ref, k=key:
                    _SPEC_PINS.pop(k, None)), pin)
    object.__setattr__(spec, "_pinned", pin)


@dataclass(frozen=True)
class PlaybookSpec:
    """One registered playbook: identity, class, native clock,
    route.  ``manageable`` is every registered playbook (the
    kill switch is universal); declaring False refuses — an
    internal-only playbook needs its own route/contract first,
    not a flag the config surface does not honour.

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

    def __getattribute__(self, name):
        # Pinned facts (census8a/9a): frozen only stops normal
        # assignment — object.__setattr__ on the registry
        # spec rerouted a native playbook onto the H1 roster,
        # and a shallow copy ALIASED the pin dict, so mutating
        # the copy's pin rerouted the registry spec itself.
        # The pin lives outside the instance (keyed by
        # identity, weakref-cleaned); field reads answer the
        # validated declaration, never the mutated dict, a
        # replaced _pinned, or a copy's shared pin.
        if name in _SPEC_FIELDS:
            entry = _SPEC_PINS.get(id(self))
            if entry is not None and entry[0]() is self:
                return entry[1][name]
            validating = _VALIDATING_SPECS.get(id(self))
            if validating is None or validating() is not self:
                # Unpinned forge (census10a): an object
                # wearing a hand-written __dict__ (route
                # rerouted, horizon restamped) is not a
                # declaration and answers no field.
                raise AttributeError(name)
        return object.__getattribute__(self, name)

    def __copy__(self):
        clone = object.__new__(type(self))
        clone.__dict__.update(self.__dict__)
        entry = _SPEC_PINS.get(id(self))
        if entry is not None and entry[0]() is self:
            _register_spec_pin(clone)
        else:
            # Copying an unpinned forge revalidates it as a
            # declaration instead of minting it a pin.
            clone.__post_init__()
        return clone

    def __deepcopy__(self, memo):
        clone = object.__new__(type(self))
        memo[id(self)] = clone
        clone.__dict__.update({
            k: (v if k == "playbook_class"
                else copy.deepcopy(v, memo))
            for k, v in self.__dict__.items()
            if k != "_pinned"})
        entry = _SPEC_PINS.get(id(self))
        if entry is not None and entry[0]() is self:
            _register_spec_pin(clone)
        else:
            clone.__post_init__()
        return clone

    def __getstate__(self):
        return {f: getattr(self, f) for f in _SPEC_FIELDS}

    def __setstate__(self, state):
        # Pickle resurrection revalidates (census9a): a forged
        # state rerouted a registered playbook to a different
        # contract-valid route without __post_init__ ever
        # running.  Exact field set, full validation, and a
        # registered name must revive as the registry spec.
        if type(state) is not dict \
                or set(state) != set(_SPEC_FIELDS):
            raise ValueError(
                "PlaybookSpec state is not a declaration")
        self.__dict__.clear()
        self.__dict__.update(state)
        self.__post_init__()
        registry = globals().get("_BY_NAME")
        if registry is not None:
            declared = registry.get(self.name)
            if declared is not None and any(
                    getattr(self, f) != getattr(declared, f)
                    for f in _SPEC_FIELDS):
                raise ValueError(
                    f"{self.name}: revived spec is not the "
                    f"registry declaration")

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
        # Integrity authority (census13a): snapshot every
        # vocabulary/helper/class-method the declaration
        # reads BEFORE any callback runs, restore on every
        # exit path (a refusal after __init__ must not
        # leave the poison behind), and refuse a
        # declaration minted under mutation.
        snap = _integrity_snapshot()
        _VALIDATING_SPECS[id(self)] = weakref.ref(self)
        try:
            self._validate_declaration()
        except BaseException as exc:
            # Callback rebinding the judge/vocab/spec
            # mid-construction (play15a) must refuse as a
            # declaration, never crash construction with
            # the rebound binding's TypeError/AttributeError
            # after the restore has already run.
            try:
                _integrity_restore(
                    snap, own_name=self.__dict__.get("name"),
                    own_id=id(self),
                    own_class=self.__dict__.get(
                        "playbook_class"))
                _rollback_tables(snap)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
            if isinstance(exc, (ValueError,
                                KeyboardInterrupt,
                                GeneratorExit)):
                raise
            raise ValueError(
                "construction rewrote the registry "
                "vocabularies or gate functions") from None
        finally:
            _VALIDATING_SPECS.pop(id(self), None)
        # Success path: this declaration's own additive
        # entries (declared vocab, spec pin) legitimately
        # landed after _validate's restore; every other
        # addition is a callback planting (census14a).
        if _integrity_restore(
                snap, own_name=self.__dict__.get("name"),
                own_id=id(self), landed=True,
                own_class=self.__dict__.get("playbook_class")):
            _rollback_tables(snap)
            raise ValueError(
                "construction rewrote the registry "
                "vocabularies or gate functions")

    def _validate_declaration(self) -> None:
        """Refuse a degenerate spec loudly at construction.

        The registry is hand-edited per earner; every field here
        routes live evaluation, so a typo must fail at import,
        never as a silently dead / misrouted / unkillable
        playbook: an undeclared route falls out of every
        partition, a junk clock is never dispatched, a string
        ``"false"`` flag reads truthy, and a NaN validity window
        never expires.  Exact types throughout: an object whose
        ``__eq__`` answers True to every route/clock/scope
        string, or a str subclass respelling a name, is a
        forged identity, not a declaration.
        """
        # Vocabulary authority (census12a): construction
        # runs the playbook's __init__, and a body clearing
        # the synonym/declared vocabularies (or planting a
        # fake declared entry for its own twin keys, or
        # rebinding a helper / the registry itself) minted
        # the twin the checks below exist to refuse.
        # Snapshot every vocabulary the declaration reads;
        # restore and refuse on any change.
        vocab_snap = _declaration_vocab_snapshot()
        # Own-field authority (census14a): a callback
        # (playbook __init__, a studies/clocks generator
        # mid-flatten, a descriptor) reaching this spec
        # through _VALIDATING_SPECS mutated route/name/
        # horizon/studies AFTER their checks, and the
        # pin then captured the forged declaration.
        # Capture the declared fields now; compare
        # before the declared-vocab recording/pin.
        declared_fields = dict(self.__dict__)
        if type(self) is not PlaybookSpec:
            # A spec subclass with a flipping route/name
            # property registers one route and executes
            # another (census8a).
            raise ValueError(
                "PlaybookSpec subclass is not a declaration")
        if type(self.name) is not str \
                or not _NAME_RE.fullmatch(self.name) \
                or len(self.name) > 48 \
                or self.name.endswith("_native"):
            raise ValueError(
                f"playbook name must be bounded snake_case text "
                f"outside the route namespace: {_junk(self.name)}")
        if _secret_dressed(self.name) \
                or _phrase_dissent(self.name):
            # A secret/dissent-bearing name (play15a)
            # leaks through every later error that names
            # the declaration; refuse it by type only.
            raise ValueError(
                "playbook name is dressed prose: "
                f"{_junk(self.name)}")
        if self.name in RESERVED_PLAYBOOK_NAMES \
                or not _vocabulary_keys(self.name) \
                or _vocabulary_keys(self.name) & _RESERVED_VOCAB \
                or _caesar_twin(self.name) \
                or _authority_twin(self.name) \
                or any(v in _RESERVED_SQUASH
                       or v.endswith("_native")
                       for v in _leet_variants(self.name)):
            raise ValueError(
                f"{self.name}: reserved route/connected name")
        cls = self.playbook_class
        if not isinstance(cls, type) \
                or Playbook not in getattr(cls, "__mro__", ()) \
                or getattr(cls, "__abstractmethods__", None):
            raise ValueError(
                f"{self.name}: playbook_class must be a concrete "
                f"Playbook subclass")
        # Census8a identity authority: a custom metaclass can
        # lie about __mro__/name/seams per read; an
        # __init_subclass__ bypass (no super()) leaves seams
        # unwrapped and no identity pin; a faked
        # __abstractmethods__ resurrects the abstract base
        # candidates(); a same-name ancestor means this class
        # overrides a measured earner's identity under its
        # census name.  Every registered playbook is plain
        # ABCMeta, pinned at creation, seams wrapped.
        if type(cls) is not abc.ABCMeta \
                or not _pin_ok_class(cls) \
                or any(c.__dict__.get("name") == self.name
                       for c in cls.__mro__[1:]):
            raise ValueError(
                f"{self.name}: playbook_class identity is not "
                f"the pinned plain declaration")
        # Extra-attr dress (play15a): secret labels /
        # dissent prose stored on the class or an
        # ancestor beside the exact gate attrs.
        for klass in cls.__mro__:
            if klass is Playbook:
                break
            _attr_dress_refused(
                self.name, vars(klass),
                own_name=self.name)
        # Renamed subclass (census14a): subclassing a
        # declared class and changing only identity/gate
        # attrs double-fires the declared scanner under a
        # second census entry.  A subclass overriding
        # measured geometry / a seam / a behaviour param
        # is an additive variant (owner_ema_dir,
        # fvg_limit_h4, the hier trigger variants).
        _identity_attrs = {
            "name", "live", "description",
            "context_description", "regime_scope",
            "session_scope", "live_threshold",
            "requires_sweep_confirmation",
            "requires_narrative_chain", "hunting_ground",
            "_abc_impl"}
        _own_extra = {
            key for key in vars(cls)
            if key not in _identity_attrs
            and not (key.startswith("__")
                     and key.endswith("__"))}
        if not _own_extra:
            for ancestor in cls.__mro__[1:]:
                declared_name = _DECLARED_CLASSES.get(
                    ancestor)
                if declared_name is not None \
                        and declared_name != self.name:
                    raise ValueError(
                        f"{self.name}: renamed subclass of "
                        f"the declared playbook "
                        f"{declared_name} double-fires it")
        for seam in ("candidates", "live_signal",
                     "check_context", "check_live_signal",
                     "export_state", "import_state"):
            defining = next(
                (c for c in cls.__mro__ if seam in c.__dict__),
                None)
            if defining is Playbook and seam == "candidates":
                raise ValueError(
                    f"{self.name}: candidates is the abstract "
                    f"base, not a declared scanner")
            if defining is not None and defining is not Playbook \
                    and not _seam_is_wrapped(
                        defining.__dict__[seam]):
                raise ValueError(
                    f"{self.name}: {seam} seam is unwrapped")
        for klass in cls.__mro__:
            if klass is Playbook:
                break
            for seam, fn in klass.__dict__.items():
                if seam.startswith("set_") and callable(fn) \
                        and not _seam_is_wrapped(fn):
                    raise ValueError(
                        f"{self.name}: {seam} seam is unwrapped")
        # Identity must agree across the census: the registry
        # name is what config/kill-switch/journal route by, the
        # class name is what the instance stamps on candidates.
        # A mismatch registers one playbook and executes
        # another (unkillable by its registered name); a
        # non-True live flag ("false"/1) is a dead-live entry
        # the census counts as executing.
        try:
            cls_name, cls_live = cls.name, cls.live
            # Double-read: a metaclass property flipping
            # name/live per read registers one identity and
            # executes another (round7 TOCTOU).
            if (cls.name, cls.live) != (cls_name, cls_live):
                cls_name, cls_live = None, None
        except (KeyboardInterrupt,
                GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk class attrs refuse, never crash
            cls_name, cls_live = None, None
        if type(cls_name) is not str or cls_name != self.name \
                or cls_live is not True:
            raise ValueError(
                f"{self.name}: playbook_class declares "
                f"name={_junk(cls_name)} live={_junk(cls_live)}")
        # The class attrs the gates read are declarations too:
        # a bogus regime/session scope never fires (dead-live),
        # a NaN/over-100 live_threshold never admits (scores
        # live on the 0-100 contract), a text "false" flag
        # reads truthy and gates the playbook forever.
        _validate_gate_attrs(
            self.name, cls, own_name=self.name)
        # Class gate capture (census14a): a callback
        # replacing hunting_ground / description with
        # different-but-valid values mid-construction
        # executed under a declaration the census never
        # read.  Compare before recording/pin below.
        try:
            cls_gate = (
                cls.regime_scope, cls.session_scope,
                cls.live_threshold,
                cls.requires_sweep_confirmation,
                cls.requires_narrative_chain,
                cls.description, cls.context_description,
                cls.hunting_ground,
                set(cls.hunting_ground.excluded),
                dict(cls.hunting_ground.bonuses))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            raise ValueError(
                f"{self.name}: playbook gate attrs "
                f"unreadable") from None
        if type(self.route) is not str or self.route not in ROUTES:
            raise ValueError(
                f"{self.name}: undeclared route {_junk(self.route)}")
        for field_name in ("native_tf", "refinement_tf",
                           "trigger_tf"):
            value = getattr(self, field_name)
            if value is None and field_name != "native_tf":
                continue
            if type(value) is not str or value not in KNOWN_TFS:
                raise ValueError(
                    f"{self.name}: {field_name} {_junk(value)} is not "
                    f"a known clock")
        # Route/clock contract: the scheduled scans run
        # hardcoded clocks per route, so home clocks that
        # contradict the route are never evaluated as declared.
        want_native, want_trigger, want_refinement = \
            _ROUTE_CLOCKS[self.route]
        eff_trigger = self.trigger_tf or self.native_tf
        if (want_native is not None
                and self.native_tf != want_native) \
                or (want_trigger == "native"
                    and eff_trigger != self.native_tf) \
                or (want_trigger not in ("native", "any")
                    and eff_trigger != want_trigger) \
                or self.refinement_tf != want_refinement \
                or _TF_INDEX[eff_trigger] \
                > _TF_INDEX[self.native_tf]:
            raise ValueError(
                f"{self.name}: route {_junk(self.route)} clock "
                f"contract is native={want_native} "
                f"trigger={want_trigger} "
                f"refinement={want_refinement}, declared "
                f"{self.native_tf}/{eff_trigger}/"
                f"{self.refinement_tf}")
        for field_name in ("manageable", "anchor_independent",
                           "reversal"):
            if type(getattr(self, field_name)) is not bool:
                raise ValueError(
                    f"{self.name}: {field_name} must be a bool")
        if self.manageable is not True:
            # The kill switch is universal and config derives
            # it from every registered name: manageable=False
            # lies in the census today and would be
            # unkillable-live if honoured.  An internal-only
            # playbook needs its own route/contract first.
            raise ValueError(
                f"{self.name}: every registered playbook is "
                f"manageable (kill switch is universal)")
        if type(self.validity_bars) is not int \
                or not 0 < self.validity_bars <= 100_000:
            raise ValueError(
                f"{self.name}: validity_bars must be a positive int "
                f"<= 100000 (a huge window never expires)")
        if type(self.chase_skip_atr) not in (int, float) \
                or not (0.0 <= self.chase_skip_atr <= 2.0):
            raise ValueError(
                f"{self.name}: chase_skip_atr "
                f"{_junk(self.chase_skip_atr)}")
        if type(self.entry_thesis) is not str \
                or self.entry_thesis not in ("limit", "market"):
            raise ValueError(
                f"{self.name}: entry_thesis {_junk(self.entry_thesis)}")
        if type(self.management_horizon) is not str \
                or self.management_horizon not in (
                    "scalp", "intraday", "swing"):
            raise ValueError(
                f"{self.name}: management_horizon "
                f"{_junk(self.management_horizon)}")
        if type(self.flip_premise) is not str \
                or (self.flip_premise
                    and not _clean_text(
                        self.flip_premise, limit=500,
                        own_name=self.name)):
            raise ValueError(
                f"{self.name}: flip_premise must be bounded "
                f"single-line text")
        # Iterator dress is unordered; exact list/tuple
        # order is the declaration (hasattr on evil
        # dress could raise out of construction).
        unordered = type(self.chart_studies) not in (
            list, tuple)
        studies = _flatten_bounded(self.chart_studies, 64)
        if studies is not None:
            # Deterministic order: a set/generator
            # declaration is the same declaration in any
            # iteration order; a declared tuple's order
            # is the declaration and stands.
            if unordered and all(
                    type(x) is str for x in studies):
                studies = sorted(studies)
            studies = tuple(studies)
            object.__setattr__(self, "chart_studies", studies)
        if type(studies) is not tuple or len(studies) > 64 \
                or any(type(x) is not str or len(x) > 48
                       or not _NAME_RE.fullmatch(x)
                       or x not in CHART_STUDIES
                       for x in studies) \
                or len(set(studies)) != len(studies) \
                or len({v for x in studies
                        for v in _leet_variants(x)}) != sum(
                    len(_leet_variants(x)) for x in studies):
            raise ValueError(
                f"{self.name}: chart_studies must be a tuple of "
                f"study names")
        unordered = type(self.clocks) not in (list, tuple)
        clocks = _flatten_bounded(self.clocks, 16)
        if clocks is not None:
            clocks = [tuple(pair) if type(pair) in (list, tuple)
                      else pair for pair in clocks]
            if unordered and all(
                    type(pair) is tuple and len(pair) == 2
                    and type(pair[0]) is str
                    for pair in clocks):
                clocks = sorted(clocks)
            clocks = tuple(clocks)
            object.__setattr__(self, "clocks", clocks)
        if type(clocks) is not tuple or any(
                type(pair) is not tuple or len(pair) != 2
                or type(pair[0]) is not str
                or pair[0] not in CLOCK_ROLES
                or type(pair[1]) is not str
                or pair[1] not in KNOWN_TFS for pair in clocks) \
                or len({pair[0] for pair in clocks}) \
                != len(clocks):
            raise ValueError(
                f"{self.name}: clocks must be (role, timeframe) "
                f"pairs over the declared roles/clocks")
        # Clock overrides WIN over the fields in the scenario
        # book / runner clock assembly, so an override that
        # contradicts the fields is two truths about one
        # playbook's clocks; role ordering must stay coherent
        # (context broadest, entry on the trigger clock,
        # management/invalidation not faster than the trigger).
        declared = dict(clocks)
        if declared.get("formation_tf", self.native_tf) \
                != self.native_tf \
                or declared.get("trigger_tf", eff_trigger) \
                != eff_trigger \
                or declared.get("entry_tf", eff_trigger) \
                != eff_trigger \
                or declared.get("refinement_tf",
                                self.refinement_tf) \
                != self.refinement_tf \
                or _TF_INDEX[declared.get(
                    "context_tf", self.native_tf)] \
                < _TF_INDEX[self.native_tf] \
                or _TF_INDEX[declared.get(
                    "management_tf", eff_trigger)] \
                < _TF_INDEX[eff_trigger] \
                or _TF_INDEX[declared.get(
                    "invalidation_tf", eff_trigger)] \
                < _TF_INDEX[eff_trigger] \
                or ("context_tf" in declared
                    and "invalidation_tf" in declared
                    and _TF_INDEX[declared["invalidation_tf"]]
                    > _TF_INDEX[declared["context_tf"]]) \
                or ("context_tf" in declared
                    and "management_tf" in declared
                    and _TF_INDEX[declared["management_tf"]]
                    > _TF_INDEX[declared["context_tf"]]):
            raise ValueError(
                f"{self.name}: clocks overrides contradict the "
                f"declared fields or role ordering: {_junk(clocks)}")
        # The seams the runner calls must exist on the class
        # AND the instance: a junk override (candidates=None
        # assigned after class creation, an __init__ shadowing
        # a seam or restamping name/live/gate attrs, a
        # metaclass property forging cls.live) registers a
        # playbook that crashes or executes as another.  The
        # runner instantiates every spec with no arguments;
        # construction proves that here, at import.
        for seam in ("candidates", "live_signal",
                     "check_context", "check_live_signal",
                     "export_state", "import_state"):
            try:
                seam_ok = callable(getattr(cls, seam, None))
            except (KeyboardInterrupt,
                    GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001 - junk seam refuses
                seam_ok = False
            if not seam_ok:
                raise ValueError(
                    f"{self.name}: playbook_class.{seam} is not "
                    f"callable")
        if getattr(cls, "check_live_signal", None) \
                is Playbook.check_live_signal:
            # The base gate returns (True, ""): a registered
            # playbook inheriting it has NO live gate while
            # the census counts it gated (round8).  Every
            # registered family declares its own owner band.
            raise ValueError(
                f"{self.name}: check_live_signal is the "
                f"inherited base pass, not a declared gate")
        try:
            instance = cls()
        except (KeyboardInterrupt,
                GeneratorExit):
            raise
        except BaseException as exc:  # noqa: BLE001 - refuse, never crash import
            raise ValueError(
                f"{self.name}: playbook_class() construction "
                f"failed: {_junk(exc)}") from None
        try:
            inst_name, inst_live = instance.name, instance.live
            if (instance.name, instance.live) != (
                    inst_name, inst_live):
                inst_name, inst_live = None, None
        except (KeyboardInterrupt,
                GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk instance refuses
            inst_name, inst_live = None, None
        try:
            inst_seams_ok = all(
                callable(getattr(instance, seam, None))
                for seam in ("candidates", "live_signal",
                             "check_context",
                             "check_live_signal"))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            inst_seams_ok = False
        if type(instance) is not cls \
                or type(inst_name) is not str \
                or inst_name != self.name \
                or inst_live is not True \
                or not inst_seams_ok:
            raise ValueError(
                f"{self.name}: instance declares "
                f"name={_junk(inst_name)} live={_junk(inst_live)} or a "
                f"junk seam")
        _validate_gate_attrs(
            f"{self.name} instance", instance,
            own_name=self.name)
        _attr_dress_refused(
            f"{self.name} instance", vars(instance),
            own_name=self.name)
        # Instance gate attrs must EQUAL the class declaration,
        # not merely be individually sound: an __init__
        # shadowing live_threshold=0.0 (valid range) executes
        # under a gate the census never declared (round8).
        for attr in ("regime_scope", "session_scope",
                     "live_threshold",
                     "requires_sweep_confirmation",
                     "requires_narrative_chain", "description",
                     "context_description"):
            inst_v, cls_v = getattr(instance, attr), getattr(cls, attr)
            if type(inst_v) is not type(cls_v) or inst_v != cls_v:
                raise ValueError(
                    f"{self.name}: instance shadows {attr} "
                    f"{_junk(inst_v)} != class {_junk(cls_v)}")
        if instance.hunting_ground is not cls.hunting_ground:
            raise ValueError(
                f"{self.name}: instance replaces hunting_ground")
        # Reentrancy: __init__ may restamp the CLASS (name/live/
        # gates/seams) while the instance shadows sound values;
        # the census reads the class, so it must still declare
        # this playbook after construction (census7a).
        try:
            post_name, post_live = cls.name, cls.live
            post_seams = all(
                callable(getattr(cls, seam, None))
                for seam in ("candidates", "live_signal",
                             "check_context",
                             "check_live_signal"))
        except (KeyboardInterrupt,
                GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            post_name, post_live, post_seams = None, None, False
        if type(post_name) is not str or post_name != self.name \
                or post_live is not True or not post_seams:
            raise ValueError(
                f"{self.name}: construction restamped the class "
                f"name={_junk(post_name)} live={_junk(post_live)}")
        _validate_gate_attrs(
            self.name, cls, own_name=self.name)
        # Class extra-attr recheck (census15a): an
        # __init__ restamping a class note/pass/deque
        # after the pre-construction dress check stored
        # the dissent/secret beside the exact fields.
        for klass in cls.__mro__:
            if klass is Playbook:
                break
            _attr_dress_refused(
                self.name, vars(klass),
                own_name=self.name)
        if not _pin_ok_class(cls):
            raise ValueError(
                f"{self.name}: construction restamped the "
                f"pinned identity/seams")
        if _module_vocab_restore(
                vocab_snap,
                own_keys=(_vocabulary_keys(self.name)
                          | set(_leet_variants(self.name))
                          | {id(self)}),
                own_name=self.name):
            raise ValueError(
                f"{self.name}: construction rewrote the "
                f"registry vocabularies")
        # A registered name redeclared with different facts
        # (census10a) is the pickle forge through the front
        # door: constructor / dataclasses.replace rerouting
        # sweep_reversal to native minted a second, different
        # declaration of a census playbook.  Identical facts
        # are the same declaration (copy/replace/revival).
        registry = globals().get("_BY_NAME")
        if registry is not None:
            declared = registry.get(self.name)
            if declared is not None and any(
                    getattr(self, f) != getattr(declared, f)
                    for f in _SPEC_FIELDS):
                raise ValueError(
                    f"{self.name}: redeclaration is not the "
                    f"registry declaration")
        # Own-field / class-gate compare (census14a):
        # the declaration judged above is the declaration
        # pinned below, or it is refused.  Studies/clocks
        # compare against the normalization of an exact
        # container; a generator's final tuple was judged
        # as stored, and its side effects on every other
        # field are caught here.
        def _normalized(field_name, captured):
            if type(captured) not in (list, tuple, set,
                                      frozenset):
                return None
            items = list(captured)
            if field_name == "clocks":
                items = [tuple(pair)
                         if type(pair) in (list, tuple)
                         else pair for pair in items]
            if type(captured) in (set, frozenset):
                items = sorted(items)
            return tuple(items)

        fields_mutated = bool(
            set(self.__dict__) - _SPEC_FIELDS - {"_pinned"})
        for field_name in _SPEC_FIELDS:
            if field_name not in self.__dict__ \
                    or field_name not in declared_fields:
                fields_mutated = True
                break
            current = self.__dict__[field_name]
            captured = declared_fields[field_name]
            if field_name in ("chart_studies", "clocks"):
                expected = _normalized(
                    field_name, captured)
                if expected is not None \
                        and current != expected:
                    fields_mutated = True
                    break
                continue
            if type(current) is not type(captured) \
                    or current != captured:
                fields_mutated = True
                break
        if fields_mutated:
            raise ValueError(
                f"{self.name}: construction mutated the "
                f"declared spec fields")
        try:
            cls_gate_now = (
                cls.regime_scope, cls.session_scope,
                cls.live_threshold,
                cls.requires_sweep_confirmation,
                cls.requires_narrative_chain,
                cls.description, cls.context_description,
                cls.hunting_ground,
                set(cls.hunting_ground.excluded),
                dict(cls.hunting_ground.bonuses))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            cls_gate_now = None
        if cls_gate_now is None or any(
                now is not was and now != was
                for now, was in zip(cls_gate_now, cls_gate)):
            raise ValueError(
                f"{self.name}: construction restamped the "
                f"class gate attrs")
        # Leet/vocabulary-twin declaration (census9a/10a):
        # check-and-record atomically, so two respelled
        # twins constructed concurrently cannot both declare.
        variants = _leet_variants(self.name)
        # Caesar keys claim identity only against the
        # registry/reserved (_caesar_twin), never between
        # two honest declarations.
        vocab = _vocabulary_keys(self.name) - {
            _caesar(self.name, step) for step in range(1, 26)}
        # Same name, different facts (census14a): a
        # non-registry name declared twice with different
        # identity facts (route/clocks/horizon/thesis/
        # flags) is two declarations of one playbook;
        # identical facts are the same declaration
        # (copy/replace/revival).  Tuning / metadata
        # dress (validity, chase, studies, clock-role
        # overrides) is not identity.
        facts = tuple(
            (field, self.__dict__[field])
            for field in (
                "native_tf", "route", "manageable",
                "refinement_tf", "trigger_tf",
                "entry_thesis",
                "management_horizon", "anchor_independent",
                "reversal"))
        with _DECLARED_LOCK:
            prior_facts = _DECLARED_FACTS.get(self.name)
            if prior_facts is not None \
                    and prior_facts != facts:
                raise ValueError(
                    f"{self.name}: redeclaration with "
                    f"different facts is not the declared "
                    f"playbook")
            for variant in variants:
                prior = _DECLARED_SQUASH.get(variant)
                if prior is not None and prior != self.name:
                    raise ValueError(
                        f"{self.name}: leet respelling of the "
                        f"declared playbook {prior}")
            for key in vocab:
                prior = _DECLARED_VOCAB.get(key)
                if prior is not None and prior != self.name:
                    raise ValueError(
                        f"{self.name}: vocabulary respelling "
                        f"of the declared playbook {prior}")
            for variant in variants:
                _DECLARED_SQUASH[variant] = self.name
            for key in vocab:
                _DECLARED_VOCAB[key] = self.name
            _DECLARED_FACTS[self.name] = facts
            _DECLARED_CLASSES[cls] = self.name
        if type(self) is not PlaybookSpec:
            # A callback swapping the validating spec's
            # __class__ mid-construction (play15a) pins a
            # subclass declaration the census never read.
            raise ValueError(
                "PlaybookSpec subclass is not a declaration")
        # Pin the validated facts (see __getattribute__).
        _register_spec_pin(self)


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

# Hunting grounds are per-playbook gate data, but most
# classes inherit a SHARED mutable HuntingGround from an
# intermediate base (one object gated 67 registered
# playbooks): mutating one class's excluded/bonuses would
# silently gate every sharer while the census stayed put.
# The registry takes ownership at import: each registered
# class gets its own copy, contents unchanged.
_HG_SNAPSHOT = [(s.playbook_class,
                 s.playbook_class.hunting_ground)
                for s in PLAYBOOK_REGISTRY]
for _hg_cls, _hg in _HG_SNAPSHOT:
    _hg_cls.hunting_ground = HuntingGround(
        excluded=set(_hg.excluded), bonuses=dict(_hg.bonuses))
del _HG_SNAPSHOT, _hg_cls, _hg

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

#: The roster partition: the pure H1 roster PLUS the range
#: family (whose scheduled §G evaluation contract above is
#: additional).  The five family partitions below are NOT in
#: this tuple — the runner's ``_get_playbooks`` builds the
#: trigger-path set as ROSTER_SPECS + VOL_SPECS + TREND_SPECS
#: + AUCTION_SPECS + REVERSION_SPECS + SESSION_SPECS
#: (origination, owner order 2026-11-25: the families'
#: scheduled scans register live setups, and the trigger path
#: routes them under their own routes).  Registry partition:
#: ROSTER_SPECS ∪ NATIVE_SPECS ∪ VOL_SPECS ∪ TREND_SPECS ∪
#: AUCTION_SPECS ∪ REVERSION_SPECS ∪ SESSION_SPECS == the
#: full registry, disjointly (import-checked below); the only
#: partition NOT on the trigger path is NATIVE_SPECS, whose
#: playbooks run on their own clocks.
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
    ROUTE_NATIVE:
        "NO flat score floor (judgment route): native "
        "candidates execute through the desk-native judgment "
        "path, where the weighed Asymmetry evidence decides; "
        "cfg.min_score is not a native floor.  Bespoke "
        "exceptions declare their own entries below "
        "(native:qm_d1's macro floor; native:qm_m5's "
        "no-floor judgment route)",
    ROUTE_NATIVE + ":qm_m5":
        "NO score floor (judgment route): the weighed Asymmetry "
        "evidence decides; the sleeve base score (60.0) is a "
        "ranking placeholder and is never a floor input",
    ROUTE_NATIVE + ":qm_d1":
        "MACRO_SWING_OPEN Asymmetry floor (Path B): floor_for "
        "row applied to the Asymmetry total in "
        "_execute_qm_d1_candidate",
})


#: Routes whose playbooks cannot re-emit on the pending
#: re-score path: native playbooks are not in the H1 roster
#: the re-score reads.  Absence there proves nothing about a
#: resting limit — it is not "setup gone" evidence.
_DECAY_EXEMPT_ROUTES: frozenset = frozenset({ROUTE_NATIVE})


def decay_exempt(playbook_name: str) -> bool:
    """True when a pending must not collect re-score evidence.

    Step 2 (2026-10-27): decay re-scores on the H1 roster frame
    against ``min_score`` (legacy 60.0) — but the judgment route
    (native qm_m5) has NO floor by FLOOR_AUTHORITY, and native
    playbooks are not even in the H1 roster, so a re-score returns
    "gone" for every native pending and decay cancels it within
    ``score_decay_bars`` H1 closes (the 2026-10-26 4019.16 cancel).
    The same fabricated-"gone" shape applies to every native
    playbook — the exemption is therefore derived from the
    spec's ROUTE, not from a FLOOR_AUTHORITY text prefix that
    only qm_m5 happened to carry.  Exempt routes skip the
    re-score evidence; expiry, bias-flip, invalidation and
    the other validity evidence still guard the pending.
    Roster, range and family playbooks are in the re-score
    roster and keep their re-score.
    """
    spec = spec_for(playbook_name)
    return spec is not None \
        and spec.route in _DECAY_EXEMPT_ROUTES

#: Names the Telegram control surface may manage (kill switch,
#: /config, /playbooks).  Today: every registered playbook.
MANAGEABLE_NAMES: tuple[str, ...] = tuple(
    s.name for s in PLAYBOOK_REGISTRY if s.manageable)

# Route-derivation integrity, checked at import: the
# partitions must cover the registry exactly and disjointly
# (a route added to ROUTES without a partition would register
# playbooks nothing evaluates), every route must carry floor
# authority (a missing entry presents an incomplete census
# in the manifest), every registered playbook must be
# manageable, and no order-route label may collide with a
# playbook name.
_PARTITION_NAMES = [s.name for part in (
    ROSTER_SPECS, NATIVE_SPECS, VOL_SPECS, TREND_SPECS,
    AUCTION_SPECS, REVERSION_SPECS, SESSION_SPECS)
    for s in part]
if sorted(_PARTITION_NAMES) != sorted(PLAYBOOK_NAMES) \
        or len(set(_PARTITION_NAMES)) != len(_PARTITION_NAMES):
    raise ValueError(
        "route partitions do not cover PLAYBOOK_REGISTRY "
        "exactly")
if any(route not in FLOOR_AUTHORITY for route in ROUTES):
    raise ValueError("route without FLOOR_AUTHORITY entry")
if MANAGEABLE_NAMES != PLAYBOOK_NAMES:
    raise ValueError("registered playbook is not manageable")
if any((f"{s.name}_native" if s.route == ROUTE_NATIVE
        else s.route) in _BY_NAME for s in PLAYBOOK_REGISTRY):
    raise ValueError(
        "order-route label collides with a playbook name")
del _PARTITION_NAMES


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


#: Immutable, nested, and NOT aliased to the raw table:
#: wrapping the raw dicts directly would let a mutation of
#: ``_POLICY_PARAMS_RAW`` rewire every position managed under
#: that policy id through the proxy while the registry census
#: still reported the declared policy.
POLICY_PARAMS = MappingProxyType({
    pid: MappingProxyType(copy.deepcopy(params))
    for pid, params in _POLICY_PARAMS_RAW.items()})
# The raw table itself is immutable too (play15a): a
# construction callback restamping an inner policy dict
# declared clean while the proxy copy read honest.
_POLICY_PARAMS_RAW = MappingProxyType({
    pid: MappingProxyType(params)
    for pid, params in _POLICY_PARAMS_RAW.items()})

if set(POLICY_PARAMS) != set(MANAGEMENT_POLICIES):
    raise ValueError(
        "POLICY_PARAMS does not cover MANAGEMENT_POLICIES")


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
    if type(horizon) is not str:
        # An object whose __eq__ answers True to "scalp" is
        # not a declared horizon.
        raise ValueError(
            f"unknown management horizon {_junk(horizon)}")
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
    raise ValueError(f"unknown management horizon {_junk(horizon)}")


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
