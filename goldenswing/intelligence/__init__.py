"""GoldenSwing intelligence — vertical slice (blueprint §4-§7).

Independent per-timeframe market intelligence, typed multi-timeframe
relationships, strategy-specific timeframe-role maps, canonical chart
specs + visual QA, simulated execution, and reproducible run records.

This is a NEW module for the vertical slice.  It imports the live
engine's readers/stack where they are real, but it does not modify
the live engine's behaviour.  All execution here is SIMULATED —
research/replay signals are refused at the live submission boundary
(blueprint §14; the 4bd5a5dd execution-isolation boundary).
"""
