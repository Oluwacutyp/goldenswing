"""SMC reference implementation — pyvsmc detectors, vendored.

GoldenSwing's own SMC detectors grew inside playbooks, the chart
structure module and the v2 confluence tracker, each with its own
semantics (tie handling, mitigation definition, confirmation lag,
caps). This package is the independent yardstick: the tested,
vectorized detectors from pyvsmc 0.3.7
(https://github.com/Khaymat/pyvsmc, MIT, Copyright (c) 2026
vector_smc contributors), vendored 2026-12-12 with only these
adaptations:

* Polars helpers / ``polars_ext`` dropped — Polars is not a GS
  dependency and GS frames are pandas/NumPy. The NumPy core is the
  whole detector surface; nothing is lost.
* Numba stays optional exactly as upstream (``find_spec`` guard in
  ``fvg`` / ``structure``): with no numba installed the pure-NumPy /
  Python-scan paths run and GS boot is unaffected. Numba is NOT added
  to GS dependencies.
* FVG ``inverted`` (IFVG) made path-independent: upstream's fallback
  claimed inversion on full fill when ``close`` was omitted while its
  numba path required a close beyond the far edge. Here IFVG always
  means close-through; no closes, no IFVG claim.
* Docstring module paths renamed.
* Input validation (reader4 slice C): corrupt bar = absent, never
  evidence.  Non-finite / non-positive / string / bool / impossible
  OHLC is NaN in every detector (an inf high minted a swing and a
  BOS level upstream); junk parameters and non-bool injected masks
  are a named ``ValueError``; flat windows fabricate no swings in
  any tie mode (``tie="all"`` gained the prominence requirement);
  the default tie is ``"first"``; a NaN bar no longer re-arms a
  broken structure level.  Detector definitions on sound bars are
  unchanged.
* Reader5 slice C: masked prices/masks are absent (``np.asarray``
  unmasked them into swings); a nearer structure level confirmed
  mid-excursion does not re-trigger the same BOS; IFVG is any
  close through the far edge at/after the full fill, not only on
  the fill bar; a dual liquidity sweep's level is unknown (NaN),
  not the high side's; the cross-check refuses corrupt/duplicate
  bar sets and junk windows at its seam instead of classifying
  the lie as a definitional difference.

Detector logic is otherwise byte-faithful, so
:mod:`goldenswing.smc_reference.crosscheck` measures GS's detectors
against the upstream definitions, not against a rewrite.

Role: measurement infrastructure. Nothing here gates, sizes or
triggers a live trade, and it is not a shadow tier — it produces no
signals. If the cross-check proves a GS detector wrong, that is
reported and fixed in the GS detector; the reference is never
silently swapped in.

Causality contract (upstream ``test_causality.py`` is the bar, ported
in ``tests/test_smc_reference.py``): a fractal swing at bar ``s`` is
only usable from ``s + window_size``; structure/zones/liquidity shift
by that confirm lag. FVG mitigation / IFVG and OB mitigation are
lifecycle facts about future bars, labelled by their index — they
describe what happened after formation, never what was known at
formation.

ATR: no detector here needs ATR. Anything expressing a size in ATR
units (the cross-check's gap-size stats) routes through
``goldenswing.live.atr.atr_series`` — Wilder, the one ruler.
"""
from __future__ import annotations

from .fvg import FVGResult, detect_fvg
from .liquidity import LiquidityResult, detect_liquidity
from .order_blocks import OrderBlockResult, detect_order_blocks
from .structure import StructureResult, detect_structure
from .swings import SwingResult, detect_swings
from .zones import ZoneResult, detect_zones

__all__ = [
    "FVGResult",
    "LiquidityResult",
    "OrderBlockResult",
    "StructureResult",
    "SwingResult",
    "ZoneResult",
    "detect_fvg",
    "detect_liquidity",
    "detect_order_blocks",
    "detect_structure",
    "detect_swings",
    "detect_zones",
]

#: Upstream version this vendoring is faithful to.
UPSTREAM = "pyvsmc 0.3.7 (Khaymat/pyvsmc, MIT)"
