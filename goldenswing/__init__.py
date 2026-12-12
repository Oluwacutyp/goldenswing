"""GoldenSwing — an aware market-reading trading system.

Phase 1: MarketReader (awareness layer) + GoldenSwing detector
(big, backed swing moves).  See README.md for the architecture.
"""
__version__ = "0.1.0"

# Windows cp1252 consoles raise on emoji prints (owner live crash
# 2026-12-12); importing the package guards stdout/stderr.
from goldenswing.console import force_utf8_console as _force_utf8

_force_utf8()
