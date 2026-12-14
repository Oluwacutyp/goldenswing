"""Per-playbook evidence map (owner, 2026-10-26).

Truthful answer to: which recorded features actually affect a
decision, and which are recorded evidence only?  Read from the
code on 2026-10-26 (playbook live_signal bodies, the runner's
trigger path `_run_one_playbook`, and `_census_for_record`) —
not from feature lists or marketing names.

Two rules the whole map rests on:

1. CENSUS IS A DECISION INPUT ONLY WHERE MEASURED.  The wired
   census families (chart patterns, premium/discount, breaker /
   mitigation blocks, relative strength, engulfing, named
   candle taxonomy) are recorded by `_census_for_record` on
   live evaluations only.  No family currently carries a
   judgment read: premium/discount and the named-candle
   taxonomy earned one in 6688404 but failed confirmation on
   the full inversion population in the 2026-12-12 re-measure
   (execution/census_reads.py); every family is recorded
   evidence only, and their markers say so with the measured
   reason.
   A census family appearing on an assessment is groundwork,
   not integration, until the measurement earns it a read.
   Legacy SMC is partially integrated in exactly the sense
   the marker says: breaker + mitigation blocks are recorded
   from live/patterns.py helpers, while the structure /
   order-block / FVG helpers there remain unconsumed legacy
   duplicates — live SMC evidence comes from the playbooks
   and live/zones.py.
2. A DETECTOR'S OWN INPUTS ARE ITS DECISION INPUTS.  Each
   roster detector reads only its own timeframe's closed OHLC
   (plus its own tracker state and, where noted, session
   windows or the causally sliced H4 frame).  No roster
   detector reads census families, DXY/silver, or another
   playbook's output.  What the shared trigger path then adds
   (asymmetry score, hard lines, floors, journey/zone context,
   D1 bias as weighed evidence — never a veto) is listed
   separately under SHARED_DECISION_INPUTS so it is never
   confused with a playbook's own detector.

Coverage is test-pinned: the keys here must equal the
playbook registry (test_assessment_journal_audit).  A new
playbook that is not added to this map fails the suite —
that is the anti-drift mechanism.  Rows flagged UNCERTAIN
state the open question instead of resolving it by guess.
"""
from __future__ import annotations

#: Census families that carry a judgment read by measurement
#: (execution/census_reads.py).  Empty since the 2026-12-12
#: re-measure: premium/discount and the named-candle taxonomy
#: failed confirmation on the full inversion population
#: (levels +0.35R/+0.44R n=99, inversions -0.06R/-0.05R n=752).
CENSUS_DECISION: tuple = ()

#: Census families: recorded evidence only, on every playbook.
CENSUS_EVIDENCE_ONLY = (
    "chart_patterns",
    "premium_discount",
    "named_candlestick_taxonomy",
    "breaker_blocks",
    "mitigation_blocks",
    "relative_strength",
    "engulfing",
    "internal_external_structure",
)

#: What the shared h1_trigger path adds beyond the detector
#: (runner._run_one_playbook).  Decision-bearing, but shared —
#: never attributed to one playbook's detector.
SHARED_DECISION_INPUTS = (
    "asymmetry score (live/asymmetry.py) — the decision number",
    "hard lines only: declaration gates + manipulation filter",
    "per-style score floor (style/family, not a flat min_score)",
    "journey/zone context (zone behind the setup, magnet, "
    "journey geometry)",
    "structural D1 bias — weighed as evidence, NEVER a veto",
    "order-path invariants OUTSIDE any model: friction gate, "
    "margin, RiskPool, max drawdown / positions / losses",
)

#: Funding events earn a held position's breakeven (management),
#: never an entry.
SHARED_MANAGEMENT_ONLY = (
    "funding events (structure/displacement/sweep prints) — "
    "management only, never entry evidence",
)

#: Per-playbook map.  "detector" = what live_signal actually
#: reads; "authority" = which route may order; "notes" =
#: anything a reader must not over-read.
PLAYBOOK_EVIDENCE: dict[str, dict] = {
    "fvg_limit": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC + FVG tracker state; "
                    "first touch of a holding gap, limit at the "
                    "near edge",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "DOES NOT REPRODUCE on MT5 XAUUSDm (measured "
                 "2026-12-11, A/B gs-fvg-ab-verify): negative on "
                 "both timeframes (H2 -0.011 M15, -0.148 H1); the "
                 "OANDA validation it was built on does not "
                 "transfer to this feed.  Do NOT cite it as live "
                 "evidence on MT5.  Kept registered (deletion is "
                 "only for unwanted capability) — the A/B's FVG "
                 "shape lives in fvg_edge_m15.",
    },
    "fvg_midline": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC + FVG tracker state; "
                    "fresh CHoCH, resting limit at the midline "
                    "of a fresh untraded FVG",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Measured 2026-12-12 roster lane base +0.716R n=218 halves +1.141/+0.291.",
    },
    "inversion": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC + own FVG registry; "
                    "gap formed, bar CLOSES through the whole "
                    "gap (inversion), later bar retests without "
                    "a reclaim close — the retest bar's close IS "
                    "the entry; there is no second trigger "
                    "predicate after it",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "The 2026-10-26 assessment's inversion WATCH "
                 "came from a warmup_scan sweep: the detector "
                 "predicates (formed/inversion/retest indices) "
                 "are on the record, but the scan is not the "
                 "trigger path and records no trigger verdict.",
    },
    "judas_swing": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC + session windows "
                    "(DST-aware); Asia-edge sweep that fails, "
                    "then the real move at the London open",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Measured 2026-12-12 roster lane base +0.648R n=42 halves +0.737/+0.559.",
    },
    "killzone_open": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC + session blocks; "
                    "session-range break + retest at a session "
                    "open, dies at the session boundary or 6 "
                    "bars after breakout",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Measured 2026-12-12 roster lane base +0.485R n=189 halves +0.569/+0.402.",
    },
    "narrative": {
        "route": "h1_roster",
        "detector": "institutional chain over resampled frames "
                    "derived from the input frame: HTF zone -> "
                    "liquidity sweep -> displacement -> "
                    "CHoCH/BOS + FVG -> entry (FVG / OB / "
                    "breaker / mitigation block)",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "UNCERTAIN (flagged, not resolved): the chain's "
                 "frames are resampled from the input frame, "
                 "so they carry no future data, but their "
                 "granularity is derived, not native ticks — "
                 "a reader should not treat narrative's M15/M5 "
                 "reads as native M15/M5 bars.",
    },
    "order_block": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC; last opposing candle "
                    "before a displacement bar (body >= max(1.0 "
                    "x ATR14, threshold))",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Measured 2026-12-12 roster lane base +0.328R n=172 halves +0.490/+0.166.",
    },
    "retracement_trap": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC + swing fractals "
                    "(n=3); false breakdown/breakout trap at a "
                    "confirmed swing level",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Measured 2026-12-12 roster lane base -0.077R n=222 halves -0.189/+0.035; stays live, desk governs.",
    },
    "sweep_reversal": {
        "route": "h1_roster",
        "detector": "bar states on the entry frame; sweep -> "
                    "displacement + CHoCH/BOS confirmation",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Re-measured 2026-12-13 post day-boundary fix "
                 "(NY trading day): score>=60 +0.353R PF 1.73 "
                 "n=197 halves +0.422/+0.241 on MT5 export "
                 "(was +0.254R PF 1.50 n=201 under UTC "
                 "definitions) — earns better correct. "
                 "UNCERTAIN (flagged, not resolved): the "
                 "detector's docstring still describes a "
                 "daily-bias veto (Phase-2 wording).  The "
                 "shared trigger path weighs D1 as evidence, "
                 "never a veto; whether the detector itself "
                 "still vetoes internally was not verified in "
                 "this pass.",
    },
    "trendline_retest": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC + trendline state; "
                    "break of a respected trendline, 2 bars "
                    "away, first return touch within 12 bars",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Measured 2026-12-12 roster lane base +0.132R n=38 halves +0.204/+0.060. Re-measured 2026-12-13 post day-boundary fix: +0.240R PF 1.42 n=23 halves +0.083/+0.534 on MT5 export (was +0.298R n=22 under UTC daily bias) — still earns both halves.",
    },
    "turtle_soup": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC; failed breakout of a "
                    "20-bar extreme",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Measured 2026-12-12 roster lane base -0.060R n=44 halves +0.045/-0.166; stays live, desk governs.",
    },
    "v_reversal": {
        "route": "h1_roster",
        "detector": "own-TF closed OHLC; sharp V spike — fresh "
                    "20-bar extreme + capitulation reclaim",
        "authority": "h1_trigger streaming evaluation only; "
                     "scheduled scans observe, never route",
        "notes": "Measured 2026-12-12 roster lane base -0.070R n=80 halves -0.130/-0.010; hier thin +0.198R n=29 not wired.",
    },
    "range_sweep_reclaim": {
        "route": "range_h4_h1 (§G)",
        "detector": "H4 range state (causally sliced: only H4 "
                    "bars closed by the H1 bar feed the "
                    "detector) + H1 refinement; sweep of a "
                    "range edge reclaimed",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "D1 bias is recorded as context only, never "
                 "consulted as permission (§G: D1 never vetoes).",
    },
    "range_qm": {
        "route": "range_h4_h1 (§G)",
        "detector": "H4 range state (causally sliced, as "
                    "above) + H1 refinement; QM structure "
                    "inside the range",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "D1 bias is context only (§G).",
    },
    "range_mean_reversion": {
        "route": "range_h4_h1 (§G)",
        "detector": "H4 range state (causally sliced, as "
                    "above) + H1 refinement; fade of a range "
                    "edge",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "D1 bias is context only (§G).",
    },
    "range_compression_breakout": {
        "route": "range_h4_h1 (§G)",
        "detector": "H4 range state (causally sliced, as "
                    "above) + H1 refinement; compression then "
                    "breakout of the range",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "D1 bias is context only (§G).",
    },
    "vol_expansion_escape": {
        "route": "volatility_expansion (Pass 7a scheduled)",
        "detector": "the MarketSituation's TFStates + the "
                    "formation TF's closed bars: a Bollinger "
                    "squeeze run (>= 5 bars) with ATR "
                    "contraction (atr_regime method) defines "
                    "the coil on H4/H1/M15; corroboration = "
                    "another TF's contracting state in the "
                    "situation; displacement close beyond "
                    "the coil, entry at the ACCEPTANCE close "
                    "(a following bar whose whole range holds "
                    "beyond the coil)",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "Distinct from range_compression_breakout: "
                 "that playbook trades a RangeDetector range "
                 "OBJECT on H4 in the D1-flat range regime, "
                 "entering on the breakout close; this family "
                 "reads no range object and no regime verdict "
                 "— the coil is the volatility state's own "
                 "geometry on the squeeze's clock, and the "
                 "entry is the acceptance close, never the "
                 "breakout print.",
    },
    "vol_failed_expansion": {
        "route": "volatility_expansion (Pass 7a scheduled)",
        "detector": "same coil + trigger as "
                    "vol_expansion_escape; the resolution is "
                    "a close back INSIDE the coil before any "
                    "acceptance (within 3 formation bars of "
                    "the trigger) — the escape rejected. "
                    "Fade to the coil mid, then the opposite "
                    "edge; stop beyond the escape's excursion "
                    "extreme",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "The family's second hypothesis shares the "
                 "escape's coil/trigger measurement by "
                 "construction (one state machine, two "
                 "resolutions) — it is not a separate "
                 "detector and cannot double-fire with the "
                 "escape on the same sequence.",
    },
    "trend_impulse_pullback": {
        "route": "trend_momentum (Pass 7b scheduled)",
        "detector": "two clocks, causally sliced: the "
                    "formation TF's (H4 / D1) closed bars + "
                    "the trigger TF's (H1 / H4) closed bars "
                    "+ the MarketSituation snapshot.  The "
                    "trend STATE is read from the situation "
                    "(formation TF's canonical bias + bedrock "
                    "structure phase + the formation->trigger "
                    "relationship kind); the sequence is "
                    "measured on the formation bars "
                    "(confirmed-swing impulse break with "
                    "momentum sustained at the extreme; "
                    "pullback retracing 0.15-0.85 of the leg "
                    "with no formation close beyond the "
                    "impulse origin; counter-momentum never "
                    "sustained; formation momentum never "
                    "absorbed at the turn); the entry is the "
                    "pullback's minor-structure turn on the "
                    "trigger clock",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "Distinct from trendline_retest / fvg_*: "
                 "those are level-return patterns (price "
                 "returns to a drawn level / gap).  This "
                 "family reads no level — its trigger is "
                 "the momentum state transition (the "
                 "pullback's structure turn) and its "
                 "invalidation is the trend's structural "
                 "death point (a formation close beyond the "
                 "defended swing / the impulse origin), not "
                 "a level's far edge.  Phase is read from "
                 "structure (confirmed swings), never an "
                 "EMA.",
    },
    "trend_momentum_acceleration": {
        "route": "trend_momentum (Pass 7b scheduled)",
        "detector": "the formation TF's closed bars + the "
                    "MarketSituation snapshot: the trend "
                    "state must already exist (formation TF "
                    "trend-phased, canonical bias in the "
                    "trade's direction, formation->trigger "
                    "pair ALIGNED — live participation), "
                    "formation momentum sustained, velocity "
                    "(ATR-normalised close velocity) rising "
                    "and >= the 80th percentile of its own "
                    "trailing-100 distribution, and a fresh "
                    "acceptance — a close beyond the last "
                    "confirmed formation swing within the "
                    "last two formation bars, every close "
                    "since holding beyond it",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "Continuation, not breakout: a break of a "
                 "swing in a non-trend state, or without "
                 "the velocity percentile, is not this "
                 "family's signal (it is the vol family's "
                 "ground when it escapes a coil, or "
                 "nobody's).  The hypothesis shares the "
                 "family's trend-state read with "
                 "trend_impulse_pullback by construction "
                 "— one state, two entries (pullback / "
                 "continuation).",
    },
    "auction_value_acceptance": {
        "route": "auction_value (Pass 7c scheduled)",
        "detector": "two clocks, causally sliced: the "
                    "formation TF's (H1) closed bars + the "
                    "trigger TF's (M15) closed bars.  Value "
                    "is the DEVELOPING value area (the "
                    "§6.3 extension, live/"
                    "developing_value.py — the situation's "
                    "own value layer; tick-volume basis, "
                    "named on every record): a probe is a "
                    "close beyond the pre-probe VAH/VAL "
                    "after a close inside it; acceptance "
                    "is >= 2 closes holding beyond the "
                    "probed edge with the POC or the "
                    "probed edge migrated toward the probe "
                    "beyond the migration dead-band; the "
                    "entry is the M15 retest that holds "
                    "outside the probed edge (range back "
                    "to the edge, close outside, no prior "
                    "M15 close back inside)",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "Distinct from range_compression_breakout "
                 "and the range family: no RangeDetector "
                 "range object, no regime verdict — the "
                 "levels are the developing value area's "
                 "own and the trigger is the auction's "
                 "answer (acceptance), read from closes + "
                 "value migration, never a single wick. "
                 "Acceptance and rejection share one "
                 "sequence machine (the rejection row "
                 "below) and cannot double-fire on the "
                 "same probe.",
    },
    "auction_value_rejection": {
        "route": "auction_value (Pass 7c scheduled)",
        "detector": "the acceptance hypothesis's own "
                    "probe sequence: the probe is REJECTED "
                    "when a formation close returns inside "
                    "the probed value before acceptance "
                    "forms (a failed auction).  Entry at "
                    "the first M15 close after the "
                    "rejection close, while price is still "
                    "inside the rejection bar's value; "
                    "rotation targets the POC, then the "
                    "opposite edge; stop beyond the probe "
                    "extreme",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "Distinct from range_mean_reversion: that "
                 "playbook fades a range edge re-entry "
                 "toward a range mid; this hypothesis is "
                 "defined by the probe-and-answer sequence "
                 "against MIGRATING developing value, and "
                 "its targets are value's own (POC, far "
                 "edge).  The classic rotation-completion "
                 "rate (the '80% rule') is a stated "
                 "hypothesis this family's live book "
                 "validates — never an assumption in the "
                 "detector (SPEC §6.3).",
    },
    "auction_lvn_traversal": {
        "route": "auction_value (Pass 7c scheduled)",
        "detector": "the developing profile's nodes "
                    "(plateau-merged local extrema of the "
                    "tick-volume histogram): an LVN is a "
                    "local-minimum bin at or below the "
                    "stated share of the POC bin, flanked "
                    "by HVN shelves on both sides.  Entry "
                    "on the M15 close that crosses INTO "
                    "the node's span from outside it, read "
                    "against the formation value state at "
                    "the last closed H1 bar; target the "
                    "far shelf; stop beyond the near shelf",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "A close that jumps the whole span is "
                 "the traversal already done — never "
                 "chased; a close already inside the span "
                 "is not a crossing.  The shelves are the "
                 "developing day's own: an LVN exists "
                 "only once both flanking HVNs have "
                 "printed, so the read never trades a "
                 "half-formed node.",
    },
    "mean_reversion_extension_fade": {
        "route": "mean_reversion (Pass 7d scheduled)",
        "detector": "two clocks, causally sliced: the "
                    "formation TF's (H1) closed bars + the "
                    "trigger TF's (M15 / M5) closed bars.  "
                    "The extension is a formation close "
                    ">= 2 ATR beyond the ANCHORED developing "
                    "value edge (the developing state at "
                    "the last inside close — live/"
                    "developing_value.py, the §6.3 "
                    "extension; tick-volume basis, named "
                    "on every record); the stall is >= 2 "
                    "formation bars without close progress "
                    "past the extreme, the trend core's "
                    "momentum read off 'sustained', and "
                    "the live developing state NOT "
                    "migrated toward price since the "
                    "extreme bar; the entry is the trigger "
                    "clock's first minor-swing (n=2) break "
                    "in the fade's direction after the "
                    "stall confirms.  The REGIME GATE "
                    "refuses the fade when the formation "
                    "TF reads clean_trend / breakout "
                    "(named post-exhaustion states "
                    "excepted) — refusals journal as arm "
                    "records",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "Distinct from auction_value_rejection "
                 "and range_mean_reversion: 7c trades the "
                 "auction's answer to a probe AT the value "
                 "edge; the range playbook fades a range "
                 "edge re-entry toward a range mid.  This "
                 "hypothesis trades the FAR side — an "
                 "extension multiples of ATR beyond value "
                 "that is exhausting — with value's own "
                 "staged targets (POC, then the opposite "
                 "edge).  A formation close beyond the "
                 "extreme after the stall is 7c's "
                 "acceptance fact arriving and it KILLS "
                 "this family's thesis: the families "
                 "never fight over the same ground.",
    },
    "mean_reversion_failed_continuation": {
        "route": "mean_reversion (Pass 7d scheduled)",
        "detector": "the extension episode's own "
                    "structural death: the defended swing "
                    "(the most recent confirmed counter-"
                    "swing, n=3, known at the extreme bar) "
                    "broken by a formation close after the "
                    "extreme, while price was extended "
                    ">= 2 ATR beyond anchored value.  "
                    "Entry at the first trigger close "
                    "after the break, while price is still "
                    "on the extension side of the POC; "
                    "targets the POC, then the opposite "
                    "edge; stop beyond the extension "
                    "extreme",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "SPEC §6.4 registers trend_exhaustion's "
                 "mirror in THIS family (not §6.1's) so "
                 "the bookkeeping lives in one place: "
                 "the trend family journals the death as "
                 "an arm fact; this hypothesis is the "
                 "trade on that death when it happens at "
                 "extension.  It is temporally disjoint "
                 "from the extension fade by construction "
                 "(the fade's turn hunt ends where the "
                 "break begins) and exists only after the "
                 "break close — it never fades a standing "
                 "trend.",
    },
    "session_opening_breakout": {
        "route": "session_range (Pass 7e scheduled)",
        "detector": "two clocks, causally sliced: the "
                    "formation TF's (H1) closed bars + the "
                    "trigger TF's (M15) closed bars.  The "
                    "reference is the FROZEN Initial "
                    "Balance (the NY trading day's first "
                    "H1 bar — live/day_context.py, the "
                    "same day object the situation's "
                    "location.day_levels carries; frozen "
                    "when the day's second bar prints, "
                    "never widened by later bars).  The "
                    "probe is a formation close beyond "
                    "the edge; ACCEPTANCE is >= 2 closes "
                    "beyond the edge with follow-through "
                    "(a displacement close among them, "
                    "or closes progressing beyond the "
                    "probe close) — the first poke never "
                    "accepts.  Entry at the first trigger "
                    "close after the accepting close, "
                    "while that close still holds beyond "
                    "the edge and prints in a tradable "
                    "session; targets the measured "
                    "extension (the IB height projected), "
                    "then the next situation zone",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "Distinct from killzone_open: that is a "
                 "PRE-SESSION range break at the London / "
                 "NY opens on the H1 clock, entered on the "
                 "RETEST of the broken edge.  This "
                 "family's range is the day's own IB, its "
                 "entry is the acceptance itself on the "
                 "M15 read, and no retest is required or "
                 "waited for.  Distinct from 7c's "
                 "auction_value_acceptance: 7c's "
                 "reference is MIGRATING developing "
                 "value; this reference never migrates — "
                 "it is frozen at the day's second bar.  "
                 "Distinct from its own sibling "
                 "session_opening_failure: the same probe "
                 "sequence, opposite resolution — the two "
                 "can never both fire on one sequence.",
    },
    "session_opening_failure": {
        "route": "session_range (Pass 7e scheduled)",
        "detector": "the IB probe sequence's own "
                    "rejection: a formation close beyond "
                    "the frozen edge, then a formation "
                    "close back inside BEFORE the "
                    "acceptance read (two holding closes "
                    "+ follow-through) could form, "
                    "inside the resolution window.  Entry "
                    "at the first trigger close after the "
                    "rejection close, while price is "
                    "still inside the range; rotation "
                    "targets the IB mid first, then the "
                    "opposite edge (staged); stop beyond "
                    "the probe extreme",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "The failed auction at the session's "
                 "own scale: the reference is the frozen "
                 "session range and the clock is the "
                 "session's — deliberately in 7c's "
                 "language but a distinct family (7c "
                 "reads probes against developing value "
                 "that migrates through the day; this "
                 "range is set in the day's first hour "
                 "and never moves).  Acceptance forming "
                 "beyond the probe extreme after the "
                 "rejection is the failure failing — the "
                 "arm stream journals it invalidated "
                 "under the same sequence identity.",
    },
    "session_drive_reversal": {
        "route": "session_range (Pass 7e scheduled)",
        "detector": "the day's own account, three "
                    "facts: the day OPENED outside prior "
                    "value (the open vs the prior day's "
                    "value area — live/volume_profile.py "
                    "over the prior day's H1 bars; a "
                    "TICK-VOLUME profile, named "
                    "volume_basis on every record that "
                    "carries it); London's first two bars "
                    "swept the overnight (Asia) extreme "
                    "in the drive's direction (extreme "
                    "beyond the Asia edge); the sweep "
                    "bar's close came back inside the "
                    "Asia range.  Entry at the first "
                    "trigger close after the rejection "
                    "close; fade toward the IB mid first, "
                    "then the prior value edge the drive "
                    "left; stop beyond the sweep extreme",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "SPEC §6.5's opening_drive_reversal.  "
                 "The premise partitions it from its "
                 "sibling session_asia_sweep: the SAME "
                 "London sweep event is this playbook's "
                 "when the day opened outside prior "
                 "value (the drive ground) and the sweep "
                 "playbook's otherwise — one event, one "
                 "owner, never a double-fire.  Distinct "
                 "from killzone_open, which trades the "
                 "open drive's CONTINUATION on a retest; "
                 "this trades the drive's rejection at "
                 "the overnight extreme.",
    },
    "session_asia_sweep": {
        "route": "session_range (Pass 7e scheduled)",
        "detector": "the Asia range (the day's "
                    "asia-session H1 extremes — the "
                    "situation's overnight levels) raided "
                    "by one of London's first three bars: "
                    "extreme beyond the edge, close back "
                    "inside the Asia range, and no "
                    "earlier London bar CLOSED beyond "
                    "that edge (a close beyond is "
                    "acceptance territory — the raid read "
                    "dies for that side).  Only on days "
                    "that did NOT open outside prior "
                    "value.  Entry at the first trigger "
                    "close after the sweep close; "
                    "rotation to the Asia mid first, then "
                    "the opposite Asia edge (staged); "
                    "stop beyond the sweep extreme",
        "authority": "LIVE — orders through the trigger path "
                     "on the playbook's own clock",
        "notes": "SPEC §6.5's asia_range_play: the Asia "
                 "range as the day's first value, "
                 "London's raid of it as the signal.  "
                 "Distinct from the range family's "
                 "sweeps: those read a multi-day range's "
                 "edge on the H4/H1 roster clocks; this "
                 "range exists only inside one trading "
                 "day and its window is London's opening "
                 "bars by the session partition's own "
                 "labels.  Days that opened outside prior "
                 "value belong to session_drive_reversal "
                 "(the same event under the drive "
                 "premise).",
    },
    "qm_m5": {
        "route": "native M5",
        "detector": "M5 closed bars only (feeding it H1 bars "
                    "was the qm_m5 defect); QM head/neckline/ "
                    "level, break of structure, retracement, "
                    "resting limit at the POI; validity window "
                    "1 bar; source must be live_close to reach "
                    "the order path",
        "authority": "native M5 order path (live_close source, "
                     "inside validity window)",
        "notes": "Measured 2026-12-12 qmlevels lane base +0.265R n=775, spread charged.",
    },
    # Consolidated desk (owner order 2026-12-11): the reference
    # bot's QM M15, M15 QM Daily and Levels H4 SUP Buy M15.
    # Measured 2026-12-12 qmlevels lane, spread charged.
    "qm_m15": {
        "route": "native M15",
        "detector": "M15 closed bars only (the shared QM engine, "
                    "M15 params); QM head/neckline/level, break of "
                    "structure, retracement, resting limit at the "
                    "POI; validity window 1 bar; source must be "
                    "live_close to reach the order path",
        "authority": "native M15 order path (live_close source, "
                     "inside validity window)",
        "notes": "Measured 2026-12-12 qmlevels lane base "
                 "+0.277R n=252, spread charged.",
    },
    "qm_m15_daily": {
        "route": "native M15",
        "detector": "M15 closed bars only (the shared QM engine, "
                    "M15 params) + the D1 EMA(100) slope over the "
                    "last 3 completed days, which must agree with "
                    "the M15 direction; flat/unknown daily bias "
                    "means no trade; validity window 1 bar; source "
                    "must be live_close to reach the order path",
        "authority": "native M15 order path (live_close source, "
                     "inside validity window)",
        "notes": "Measured 2026-12-12 qmlevels lane causal "
                 "base +0.072R n=88 h1 negative, spread charged.",
    },
    "levels_h4_sup_buy": {
        "route": "native M15",
        "detector": "H4 confirmed swing-low support (swing_n=3) "
                    "+ M15 closed bars only, QM-confirmed since "
                    "the 2026-12-11 route fix: an M15 bar touches "
                    "the H4 level and closes above it (a hold) "
                    "AND a bullish M15 Quasimodo touch confirms "
                    "(QM level within 0.5 H4-ATR of the level, on "
                    "the hold bar or the bar before); entry is a "
                    "resting limit AT the level, stop beyond the "
                    "QM head, target the neckline (>= 1.0R or "
                    "skipped); a broken level is dead until an H4 "
                    "close reclaims it and holds one more H4 bar; "
                    "longs only; source must be live_close to "
                    "reach the order path",
        "authority": "native M15 order path (live_close source, "
                     "inside validity window)",
        "notes": "MEASURED (route fix 2026-12-11, re-measured "
                 "after Wilder ATR unification — gs-signal-web-"
                 "verify record): 22 finished trades, +34.07R, "
                 "exp +1.549, PF 4.47 on the 2026-12-11 MT5 "
                 "export, $0.24 spread. The route-fix record's "
                 "+2.277 (n=23) headline is superseded — it "
                 "predates the one-ruler ATR. Small n: the "
                 "number is the replay's, not a live promise.",
    },
    "levels_qm": {
        "route": "native M15",
        "detector": "H4 fractal swing low (swing_n=3, within the "
                    "last 20 H4 bars, causal H4 only — bars closed "
                    "before the touch) + a bullish M15 Quasimodo "
                    "whose QM level sits within 0.5 H4-ATR(14) of "
                    "that swing low; first-touch resting limit at "
                    "the QM level; longs only; source must be "
                    "live_close to reach the order path",
        "authority": "native M15 order path (live_close source, "
                     "inside validity window)",
        "notes": "MEASURED on the 2026-12-11 MT5 export, corrected "
                 "$0.24 spread: at-H4-level +15.32R, exp 0.696; "
                 "M15 QM alone +52.74R, exp 0.527 (replay script "
                 "gs-levels-qm-verify/prove/replay_levels_qm.py). "
                 "Registered 2026-12-11 — it was missing from this "
                 "map (pre-existing omission; the registry had 35 "
                 "specs, the map 34).",
    },
    # FvgGold entry shape on M15 (adopted 2026-12-11, A/B
    # gs-fvg-ab-verify, arm A1-nogates): a 3-candle FVG gap
    # (>= 25 points) traded at the gap edge — limit at the edge,
    # stop beyond the SAME edge ($4.50), target 1.5R, BE at
    # +0.5 ATR, pending expiry tied to zone lifetime (placeable
    # age [2, 20] bars, wall time <= 5h since the mid candle).
    # No author score (proven inverted), no HTF-bias gate, no
    # killzone, no $5/day loss limit.
    "fvg_edge_m15": {
        "route": "native M15",
        "detector": "M15 closed bars only: 3-candle fair-value "
                    "gap >= 25 points; resting limit at the gap "
                    "edge (buy bottom + 1.5 / sell top - 1.5); stop "
                    "beyond the same edge ($4.50 risk); target "
                    "1.5R; breakeven (SL to entry +/- 2 points) "
                    "once price moves +0.5 ATR; pending expires "
                    "with the zone (age [2, 20] bars, wall <= 5h); "
                    "source must be live_close to reach the order "
                    "path",
        "authority": "native M15 order path (live_close source, "
                     "inside validity window)",
        "notes": "MEASURED (A/B gs-fvg-ab-verify, A1-nogates, "
                 "2026-12-11 MT5 export, $0.24 spread): 896 "
                 "trades, +167.74R, exp +0.187 (H1 +0.106, H2 "
                 "+0.272, t=+5.22).  The replay number is NOT the "
                 "live expectation: the geometry floor admits "
                 "~19% of replay trades (ATR <= 6.75 at "
                 "placement); the floor-passed subset keeps exp "
                 "+0.130.  The playbook passes the floor like any "
                 "other route — it does not bypass it.",
    },
    "qm_d1": {
        "route": "native D1",
        "detector": "D1 closed bars; same QM structure as "
                    "qm_m5 (head, neckline, QM level, break of "
                    "structure, retracement, resting limit at "
                    "the POI); validity window 1 bar; source "
                    "must be live_close to reach the order path",
        "authority": "native D1 order path in the runner "
                     "(P3/A14); see note",
        "notes": "UNCERTAIN (flagged, not resolved): the "
                 "playbook docstring labels qm_d1 SHADOW while "
                 "the runner wires a live order path.  The "
                 "runner is treated as authority here; the "
                 "docstring needs reconciling, not silent "
                 "editing.",
    },
    "owner_shape": {
        "route": "owner_shape_native",
        "detector": "SMA200/50 all-align H4/H1/M15 + break-retest/"
                    "breaker trigger + M15 confirmation + M5 "
                    "structure shift; 1.5R, one active",
        "authority": "desk-native M15 route; geometry floor + "
                     "judgment + desk govern takes",
        "notes": "Registered 2026-12-12 (owner order). Measured "
                 "+0.091R PF 1.16 n=134 non-overlap.",
    },
    "owner_ema_dir": {
        "route": "owner_ema_dir_native",
        "detector": "EMA200 H1+M15 agree (owner gold direction) "
                    "+ break-retest/breaker trigger + M15 "
                    "confirmation + M5 structure shift; 1.5R, "
                    "one active",
        "authority": "desk-native M15 route; geometry floor + "
                     "judgment + desk govern takes",
        "notes": "Registered 2026-12-12 owner-method lane, "
                 "predeclared variants. Measured +0.049R "
                 "PF 1.085 n=392, halves +0.052/+0.046.",
    },
    "breaker_seq": {
        "route": "breaker_seq_native",
        "detector": "breaker trigger sequenced with conviction "
                    "re-judgment (advance >= 3); structure + "
                    "confirmation either order",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12. Conviction-seq +0.170R "
                 "n=70.",
    },
    "two_touch_seq": {
        "route": "two_touch_seq_native",
        "detector": "two-touch fade trigger sequenced with "
                    "conviction re-judgment (advance >= 3)",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12. Conviction-seq +0.179R "
                 "n=62.",
    },
    "mm_displacement": {
        "route": "mm_displacement_native",
        "detector": "liquidity pool sweep + draw-on-liquidity "
                    "bias + displacement entry after structure/"
                    "confirmation re-judgment",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12. +0.390R PF 2.01 n=34 "
                 "both halves positive; retest entry measured "
                 "negative, never produced.",
    },
    "kijun_bounce": {
        "route": "kijun_bounce_native",
        "detector": "H1 Kijun level touch/reclaim inside HTF SMA "
                    "bias + confirmation candle",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12. +0.181R PF 1.34 n=91; "
                 "Ichimoku bias score measured harmful, unused.",
    },
    "double_top": {
        "route": "double_top_native",
        "detector": "H1 double top neckline break, stop beyond "
                    "the highs, short only",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12. +0.385R PF 2.01 n=20; "
                 "double bottom measured negative, not produced.",
    },
    "sweep_reclaim_a": {
        "route": "sweep_reclaim_a_native",
        "detector": "sweep reclaim strict A+-only (score >= 80), "
                    "chart+H1 EMA200 bias, 2ATR stop, 2R target",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12. Strict A+ +0.085R n=212 "
                 "both halves positive; B grade -0.23R never "
                 "produced. MACD engine stays unregistered "
                 "(-0.046R measured).",
    },
    "rectangle_dn_bias": {
        "route": "rectangle_dn_bias_native",
        "detector": "H1 rectangle breakdown short inside H4 SMA "
                    "down-bias, stop at range mid, short only",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12. +0.610R PF 2.88 n=30 "
                 "both halves positive; rectangle-up measured "
                 "weak, not produced.",
    },
    "diamond_dn": {
        "route": "diamond_dn_native",
        "detector": "H1 diamond breakdown short, ungated, "
                    "short only",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12. +0.228R PF 1.48 n=51 "
                 "both halves positive; diamond-up dead, not "
                 "produced.",
    },
    "abcd_loose_bias": {
        "route": "abcd_loose_bias_native",
        "detector": "ABCD harmonic loose tolerance, D-zone "
                    "confirmation candle, H4 SMA bias",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12. +0.379R PF 1.84 n=18 "
                 "both halves positive; thin sample caveat.",
    },
    "pennant_m5": {
        "route": "pennant_m5_native",
        "detector": "M5 pennant continuation breakout, ungated",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.133R PF 1.25 n=152 both halves +; earns M5 only.",
    },
    "triple_top_m5": {
        "route": "triple_top_m5_native",
        "detector": "M5 triple top neckline break, short only",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.202R PF 1.42 n=39 both halves +; triple bottom catastrophic, not produced.",
    },
    "bump_run_dn_m5": {
        "route": "bump_run_dn_m5_native",
        "detector": "M5 bump-and-run breakdown, M15 SMA down-bias, short only",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.106R PF 1.20 n=79 both halves +.",
    },
    "triangle_break_dn_m5": {
        "route": "triangle_break_dn_m5_native",
        "detector": "M5 triangle breakdown, M15 SMA down-bias, short only",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.084R PF 1.15 n=296 both halves +.",
    },
    "double_top_m15": {
        "route": "double_top_m15_native",
        "detector": "M15 double top neckline break, H1 SMA down-bias, short only",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.380R PF 1.92 n=45 both halves +; double bottom dead every TF.",
    },
    "abcd_strict_m15": {
        "route": "abcd_strict_m15_native",
        "detector": "M15 ABCD strict tolerance, D-zone confirmation, H1 SMA bias",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.246R PF 1.50 n=60 both halves +.",
    },
    "triangle_break_dn_m15": {
        "route": "triangle_break_dn_m15_native",
        "detector": "M15 triangle breakdown, ungated, short only",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.109R PF 1.20 n=203 halves +0.109/+0.109.",
    },
    "bump_run_dn_m15": {
        "route": "bump_run_dn_m15_native",
        "detector": "M15 bump-and-run breakdown, ungated, short only",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.130R PF 1.25 n=86 both halves +.",
    },
    "diamond_dn_m15": {
        "route": "diamond_dn_m15_native",
        "detector": "M15 diamond breakdown, H1 SMA down-bias, short only",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.081R PF 1.14 n=89 both halves +.",
    },
    "triangle_break_dn_h1": {
        "route": "triangle_break_dn_h1_native",
        "detector": "H1 triangle breakdown, ungated, short only",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.146R PF 1.27 n=53 both halves +.",
    },
    "rectangle_dn_h4": {
        "route": "rectangle_dn_h4_native",
        "detector": "H4 rectangle breakdown, ungated, short only",
        "authority": "desk-native H4 route",
        "notes": "Registered 2026-12-12 (patterns-mtf lane). "
                 "+0.392R PF 1.97 n=15 both halves +; thin sample caveat.",
    },
    "fvg_limit_h4": {
        "route": "fvg_limit_h4_native",
        "detector": "H4 FVG first touch, limit at near edge, "
                    "0.10 ATR penetration fill",
        "authority": "desk-native H4 route",
        "notes": "Registered 2026-12-12 (weakest lane). "
                 "+0.077R n=79 halves +0.006/+0.147 "
                 "gate-passing; H1/M15 shapes negative.",
    },
    "macd_hier_m1": {
        "route": "macd_hier_m1_native",
        "detector": "MACD engine setup, D1+H4 EMA200 bias, "
                    "M1 BOS trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy lane). "
                 "+0.191R PF 1.36 n=144 halves +0.122/+0.261; "
                 "engine solo negative, hierarchy earns.",
    },
    "cisd_ha_hier": {
        "route": "cisd_ha_hier_native",
        "detector": "CISD setup, H4 Heikin Ashi bias, "
                    "M5 HA trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy lane). "
                 "+0.189R PF 1.39 n=50 halves +0.319/+0.059.",
    },
    "cloud_hier_m1": {
        "route": "cloud_hier_m1_native",
        "detector": "Ichimoku cloud-break setup, D1+H4 EMA200 "
                    "bias, M1 BOS trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy lane). "
                 "+0.319R PF 1.67 n=37 halves +0.497/+0.152.",
    },
    "cloud_ha_hier": {
        "route": "cloud_ha_hier_native",
        "detector": "Cloud-break setup, H4 Heikin Ashi bias, "
                    "M5 HA trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy lane). "
                 "+0.192R PF 1.39 n=30 halves +0.367/+0.019; "
                 "thin sample caveat.",
    },
    "fib_hier_m1": {
        "route": "fib_hier_m1_native",
        "detector": "Fib continuation 50-61.8% hold, D1+H4 "
                    "EMA200 bias, M1 BOS trigger, 1.618 "
                    "extension target",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy lane, 1.5R "
                 "+0.099R n=86); target upgraded same day "
                 "(deadcensus lane): ext1618 +0.280R PF 1.37 "
                 "n=77 halves +0.226/+0.333 on same entries.",
    },
    "bpr_hier_m1": {
        "route": "bpr_hier_m1_native",
        "detector": "M15 balanced price range, D1+H4 EMA200 "
                    "bias, M1 BOS trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (SMC-depth lane). "
                 "+0.287R n=102 halves +0.373/+0.201 exact "
                 "pipeline; limit-midpoint form +0.134R n=475.",
    },
    "ifvg_hier_m1": {
        "route": "ifvg_hier_m1_native",
        "detector": "M15 inversion FVG, D1+H4 EMA200 bias, "
                    "M1 BOS trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (deadcensus lane). "
                 "+0.316R PF 1.66 n=55 halves +0.436/+0.200; "
                 "raw iFVG worst SMC trigger solo.",
    },
    "rsi_div_counter_m1": {
        "route": "rsi_div_counter_m1_native",
        "detector": "M15 RSI divergence against D1+H4 EMA200 "
                    "bias, M1 BOS trigger in trade direction",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (deadcensus lane). "
                 "+0.250R PF 1.50 n=119 halves +0.245/+0.256; "
                 "divergence never measured before.",
    },
    "stochrsi_hier_m1": {
        "route": "stochrsi_hier_m1_native",
        "detector": "M15 StochRSI 80/20 cross, D1+H4 EMA200 "
                    "bias, M1 BOS trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (deadcensus lane). "
                 "+0.291R PF 1.60 n=161 halves +0.188/+0.393.",
    },
    "rsi_cross_hier_m1": {
        "route": "rsi_cross_hier_m1_native",
        "detector": "M15 rsi_cross indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.563R PF 2.50 n=33 halves +0.842/+0.300; solo -0.098R.",
    },
    "rsi_50_hier_m1": {
        "route": "rsi_50_hier_m1_native",
        "detector": "M15 rsi_50 indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.280R PF 1.57 n=168 halves +0.158/+0.401.",
    },
    "stoch_hier_m1": {
        "route": "stoch_hier_m1_native",
        "detector": "M15 stoch_cross indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.149R PF 1.27 n=104 halves +0.027/+0.270; solo -0.027R.",
    },
    "cci_hier_m1": {
        "route": "cci_hier_m1_native",
        "detector": "M15 cci_cross indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.186R PF 1.35 n=138 halves +0.202/+0.169; solo -0.043R.",
    },
    "vwap_hier_m1": {
        "route": "vwap_hier_m1_native",
        "detector": "M15 vwap_reclaim indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.139R PF 1.25 n=149 halves +0.044/+0.233; solo -0.035R.",
    },
    "poc_hier_m1": {
        "route": "poc_hier_m1_native",
        "detector": "M15 poc_reclaim indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.246R PF 1.50 n=81 halves +0.155/+0.336; solo -0.093R.",
    },
    "keltner_hier_m1": {
        "route": "keltner_hier_m1_native",
        "detector": "M15 keltner_break indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.309R PF 1.67 n=50 halves +0.145/+0.474.",
    },
    "bb_squeeze_hier_m1": {
        "route": "bb_squeeze_hier_m1_native",
        "detector": "M15 bb_squeeze_break indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.280R PF 1.57 n=46 halves +0.493/+0.067.",
    },
    "donchian_hier_m1": {
        "route": "donchian_hier_m1_native",
        "detector": "M15 donchian_break indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.181R PF 1.39 n=64 halves +0.292/+0.071.",
    },
    "adx_ha_hier": {
        "route": "adx_ha_hier_native",
        "detector": "M15 adx_trend_pullback indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicators lane). +0.139R PF 1.29 n=37 halves +0.216/+0.065 (HA bias+trigger).",
    },
    "supertrend_hier_m1": {
        "route": "supertrend_hier_m1_native",
        "detector": "M15 supertrend_flip indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.074R PF 1.14 n=39 halves +0.012/+0.133 thin.",
    },
    "ema_cross_hier_m1": {
        "route": "ema_cross_hier_m1_native",
        "detector": "M15 ema_cross_9_21 indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.202R PF 1.40 n=61 halves +0.362/+0.048.",
    },
    "williams_hier_m1": {
        "route": "williams_hier_m1_native",
        "detector": "M15 williams_r indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.284R PF 1.58 n=198 halves +0.308/+0.260; solo -0.033R.",
    },
    "aroon_hier_m1": {
        "route": "aroon_hier_m1_native",
        "detector": "M15 aroon_cross indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.092R PF 1.16 n=58 halves +0.178/+0.006 thin.",
    },
    "sar_hier_m1": {
        "route": "sar_hier_m1_native",
        "detector": "M15 sar_flip indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.224R PF 1.46 n=118 halves +0.211/+0.236.",
    },
    "hull_ha_hier": {
        "route": "hull_ha_hier_native",
        "detector": "M15 hull_slope indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.038R PF 1.07 n=164 halves +0.074/+0.002 thin (HA bias+trigger).",
    },
    "roc_hier_m1": {
        "route": "roc_hier_m1_native",
        "detector": "M15 roc_zero indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.294R PF 1.61 n=183 halves +0.203/+0.384.",
    },
    "tsi_hier_m1": {
        "route": "tsi_hier_m1_native",
        "detector": "M15 tsi_cross indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.374R PF 1.83 n=130 halves +0.351/+0.396.",
    },
    "ao_hier_m1": {
        "route": "ao_hier_m1_native",
        "detector": "M15 ao_zero indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.116R PF 1.21 n=59 halves +0.178/+0.056.",
    },
    "macd_hist_hier_m1": {
        "route": "macd_hist_hier_m1_native",
        "detector": "M15 macd_hist_flip indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.465R PF 2.12 n=117 halves +0.517/+0.413.",
    },
    "bb_reversion_counter_m1": {
        "route": "bb_reversion_counter_m1_native",
        "detector": "M15 bb_reversion indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). counter-bias +0.400R PF 1.91 n=91 halves +0.302/+0.497.",
    },
    "pivot_hier_m1": {
        "route": "pivot_hier_m1_native",
        "detector": "M15 pivot_reclaim indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.561R PF 2.50 n=72 halves +0.627/+0.495.",
    },
    "obv_ha_hier": {
        "route": "obv_ha_hier_native",
        "detector": "M15 obv_ema indicator setup in hierarchy",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (indicator-depth lane). +0.135R PF 1.26 n=175 halves +0.040/+0.229 (HA bias+trigger).",
    },
    "bearish_engulfing_h1_hier_m1": {
        "route": "bearish_engulfing_h1_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "tweezer_top_h1_hier": {
        "route": "tweezer_top_h1_hier_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "bearish_engulfing_m15_hier_m1": {
        "route": "bearish_engulfing_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "bearish_harami_m15_hier_m1": {
        "route": "bearish_harami_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "bullish_engulfing_m15_ha_hier": {
        "route": "bullish_engulfing_m15_ha_hier_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "dark_cloud_m15_hier_m1": {
        "route": "dark_cloud_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "hanging_man_m15_hier_m1": {
        "route": "hanging_man_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "marubozu_bearish_m15_hier_m1": {
        "route": "marubozu_bearish_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "shooting_star_m15_hier_m1": {
        "route": "shooting_star_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "tweezer_top_m15_hier_m1": {
        "route": "tweezer_top_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "ha_three_black_crows_h1_ha_hier": {
        "route": "ha_three_black_crows_h1_ha_hier_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "ha_bearish_harami_m15_hier_m1": {
        "route": "ha_bearish_harami_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "ha_hanging_man_m15_hier_m1": {
        "route": "ha_hanging_man_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "ha_inverted_hammer_m15_ha_hier": {
        "route": "ha_inverted_hammer_m15_ha_hier_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "ha_three_black_crows_m15_hier_m1": {
        "route": "ha_three_black_crows_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "ha_three_white_soldiers_m15_ha_hier": {
        "route": "ha_three_white_soldiers_m15_ha_hier_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "ha_tweezer_top_m15_hier_m1": {
        "route": "ha_tweezer_top_m15_hier_m1_native",
        "detector": "Candlestick setup in hierarchy sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (candle-hier lane).",
    },
    "sweep_reversal_ha_hier": {
        "route": "sweep_reversal_ha_hier_native",
        "detector": "Sweep-reversal setup, H4 Heikin Ashi bias, "
                    "M5 HA trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy2 lane). "
                 "+0.116R PF 1.25 n=36 halves +0.065/+0.168; "
                 "solo -0.035R.",
    },
    "inversion_hier_m1": {
        "route": "inversion_hier_m1_native",
        "detector": "Inversion setup, D1+H4 EMA200 bias, "
                    "M1 BOS trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy2 lane). "
                 "+0.350R PF 1.79 n=30 halves +0.549/+0.151; "
                 "solo +0.041R.",
    },
    "qm_m5_hier_m1": {
        "route": "qm_m5_hier_m1_native",
        "detector": "QM M5 setup, D1+H4 EMA200 bias, "
                    "M1 BOS trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy2 lane). "
                 "+0.247R PF 1.49 n=35 halves +0.131/+0.356; "
                 "solo -0.027R unified exits.",
    },
    "owner_shape_ha_hier": {
        "route": "owner_shape_ha_hier_native",
        "detector": "Owner-shape setup, H4 Heikin Ashi bias, "
                    "M5 HA trigger sequence",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 (hierarchy2 lane). "
                 "+0.458R PF 2.31 n=33 halves +0.395/+0.516; "
                 "solo +0.164R.",
    },
    "trend_breakout_hold": {
        "route": "trend_breakout_hold_native",
        "detector": "D1/H4 trend conviction >= 2.5, H1 BOS "
                    "close + next-bar hold",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12. Fixed 3R +0.545R "
                 "PF 1.88 n=41 halves +0.992/+0.400.",
    },
    "trend_combined_choch": {
        "route": "trend_combined_choch_native",
        "detector": "M15 combined trend entries in D1/H4 "
                    "conviction >= 2.5",
        "authority": "desk-native M15 route, trend-management "
                     "CHoCH exit organ",
        "notes": "Registered 2026-12-12. CHoCH exit +0.223R; "
                 "no broker TP / ladder — organ owns exit.",
    },
    "trend_ema_bounce_trail": {
        "route": "trend_ema_bounce_trail_native",
        "detector": "M5 EMA20/50 bounce rejection in D1/H4 "
                    "conviction >= 2.5",
        "authority": "desk-native M5 route, trend-management "
                     "trail exit organ",
        "notes": "Registered 2026-12-12. Swing-trail exit "
                 "+0.107R; no broker TP / ladder — organ "
                 "owns exit.",
    },
    "ob_midpoint_m15": {
        "route": "ob_midpoint_m15_native",
        "detector": "M15 OB midpoint limit, validity score >= 4 "
                    "of 7, target max(2R, next liquidity pool)",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12. Score>=4 liquidity_max "
                 "+0.569R PF 2.15 n=178 both halves positive; "
                 "ungated +0.481 n=313. Placebo: mechanism is "
                 "displacement + deep geometry, not zone magic.",
    },
    "ob_midpoint_h1": {
        "route": "ob_midpoint_h1_native",
        "detector": "H1 OB midpoint limit, validity score >= 4 "
                    "of 7, target max(2R, next liquidity pool)",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12. Score>=4 liquidity_max "
                 "+0.967R PF 3.73 n=46 both halves positive; "
                 "ungated +0.865 n=78.",
    },
    "breaker_midpoint_m15": {
        "route": "breaker_midpoint_m15_native",
        "detector": "M15 breaker midpoint limit, validity score "
                    ">= 4 of 7, target max(2R, next liquidity)",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12. Score>=4 liquidity_max "
                 "+0.576R PF 2.19 n=243 both halves positive; "
                 "ungated +0.467 n=417.",
    },
    "breaker_midpoint_h1": {
        "route": "breaker_midpoint_h1_native",
        "detector": "H1 breaker midpoint limit, validity score "
                    ">= 4 of 7, target max(2R, next liquidity)",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12. Score>=4 liquidity_max "
                 "+0.310R PF 1.55 n=70 both halves positive; "
                 "ungated +0.286 n=115.",
    },
    "fvg_midline_hier": {
        "route": "fvg_midline_hier_native",
        "detector": "FVG midline roster producer inside D1+H4 "
                    "EMA200 hierarchy bias",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12 roster lane, predeclared. "
                 "+0.920R n=66 halves +0.966/+0.875; roster base "
                 "+0.716R n=218.",
    },
    "killzone_hier": {
        "route": "killzone_hier_native",
        "detector": "Killzone-open roster producer inside D1+H4 "
                    "EMA200 hierarchy bias",
        "authority": "desk-native H1 route",
        "notes": "Registered 2026-12-12 roster lane, predeclared. "
                 "+0.532R n=94 halves +0.654/+0.411; roster base "
                 "+0.485R n=189.",
    },
    "auction_rejection_hier": {
        "route": "auction_rejection_hier_native",
        "detector": "Auction value-rejection family producer "
                    "inside D1+H4 EMA200 hierarchy bias",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12 families lane, "
                 "predeclared. +0.527R n=33 halves "
                 "+0.522/+0.531; family base +0.189R n=72.",
    },
    "qm_m5_hier": {
        "route": "qm_m5_hier_native",
        "detector": "Quasimodo M5 producer inside D1+H4 EMA200 "
                    "hierarchy bias",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-12 qmlevels lane, "
                 "predeclared, spread charged. +0.371R n=325 "
                 "halves +0.594/+0.149; qm_m5 base +0.265R n=775.",
    },
    "qm_m15_hier": {
        "route": "qm_m15_hier_native",
        "detector": "Quasimodo M15 producer inside D1+H4 EMA200 "
                    "hierarchy bias",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12 qmlevels lane, "
                 "predeclared, spread charged. +0.524R n=104 "
                 "halves +0.924/+0.125; qm_m15 base +0.277R n=252.",
    },
    "qm_m15_daily_hier": {
        "route": "qm_m15_daily_hier_native",
        "detector": "Quasimodo M15 with causal daily bias inside "
                    "D1+H4 EMA200 hierarchy bias",
        "authority": "desk-native M15 route",
        "notes": "Registered 2026-12-12 qmlevels lane, "
                 "predeclared, spread charged. +0.254R n=66 "
                 "halves +0.012/+0.495; causal daily base "
                 "+0.072R n=88.",
    },
    "rbs_ha_hier": {
        "route": "rbs_ha_hier_native",
        "detector": "M15 RBS/SBR flip retest in H4 HA bias + M5 HA trigger",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-14 (Paul setups lane, additive). +0.232R PF 1.48 n=51 halves +0.392/+0.078; solo -0.039R.",
    },
    "left_shoulder_h4_m1": {
        "route": "left_shoulder_h4_m1_native",
        "detector": "M15 left-shoulder level return, H4 EMA200 bias + M1 BOS",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-14 (Paul setups lane, additive). +0.377R PF 1.83 n=67 halves +0.387/+0.366; solo -0.009R.",
    },
    "fresh_level_h4": {
        "route": "fresh_level_h4_native",
        "detector": "Fresh H4/D1 level first-touch M15 rejection, H4 EMA200 bias",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-14 (Paul setups lane, additive). +0.155R PF 1.29 n=32 halves +0.078/+0.231; solo -0.088R. Fresh+POC confluence dead in our data (n=1 proximity, magnet negative).",
    },
    "left_shoulder_retest_counter_m1": {
        "route": "left_shoulder_retest_counter_m1_native",
        "detector": "M15 left-shoulder retest counter-bias + M1 BOS",
        "authority": "desk-native M5 route",
        "notes": "Registered 2026-12-14 (Paul setups lane, additive). +0.248R PF 1.49 n=39 halves +0.281/+0.216; solo -0.094R.",
    },
}


def evidence_map() -> dict:
    """The full map: shared inputs, census (decision families +
    evidence-only families), and one row per registered playbook."""
    return {
        "shared_decision_inputs": list(SHARED_DECISION_INPUTS),
        "shared_management_only": list(SHARED_MANAGEMENT_ONLY),
        "census_decision": list(CENSUS_DECISION),
        "census_evidence_only": list(CENSUS_EVIDENCE_ONLY),
        "playbooks": {name: dict(row)
                      for name, row in PLAYBOOK_EVIDENCE.items()},
    }
