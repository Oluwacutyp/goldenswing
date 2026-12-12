"""Candlestick library: sheet detectors + per-TF evidence."""
import numpy as np

from goldenswing.live.candle_evidence import (
    BIAS_WEIGHTS,
    candle_value,
    qm_candle_evidence,
)
from goldenswing.live.candle_taxonomy import PATTERN_NAMES, patterns_at


def _names(rows, atr=10.0):
    o = np.array([r[0] for r in rows], float)
    h = np.array([r[1] for r in rows], float)
    l = np.array([r[2] for r in rows], float)
    c = np.array([r[3] for r in rows], float)
    return dict(patterns_at(o, h, l, c, atr, len(rows) - 1))


def test_sheet_detectors_fire():
    # marubozu bullish: body = whole range, >= 0.8 ATR
    assert _names([(99, 100, 98, 99.5),
                   (100, 110, 100, 110)])["marubozu_bullish"] == 1
    # spinning top: small body, both wicks
    n = _names([(99, 100, 98, 99.5), (100, 105, 97, 102)])
    assert n.get("spinning_top_bullish") == 1
    # bullish harami inside prior bearish body
    n = _names([(110, 111, 99, 100), (102, 104, 101, 103)])
    assert n.get("bullish_harami") == 1
    # bullish kicker opens beyond prior open
    n = _names([(110, 111, 99, 100), (111, 122, 110, 121)])
    assert n.get("bullish_kicker") == 1
    assert "bullish_engulfing" not in n  # one name per event
    # three white soldiers
    n = _names([(100, 106, 99, 105), (102, 108, 101, 107),
                (104, 110, 103, 109)])
    assert n.get("three_white_soldiers") == 1
    # rising three methods
    n = _names([(100, 111, 99, 110), (109, 110, 106, 107),
                (108, 109, 105, 106), (107, 108, 104, 105),
                (106, 113, 105, 112)])
    assert n.get("rising_three_methods") == 1
    # morning doji star
    n = _names([(110, 111, 99, 100), (99, 100, 98, 99.05),
                (100, 108, 99, 107)])
    assert n.get("morning_doji_star") == 1 or \
        n.get("bullish_abandoned_baby") == 1
    for name in n:
        assert name in PATTERN_NAMES


def test_weights_are_timeframe_specific():
    # tweezer_top earns M15, inverts H1 — same name, opposite
    # evidence by clock.
    v15, _ = candle_value("M15", [("tweezer_top", -1)], -1)
    v1h, _ = candle_value("H1", [("tweezer_top", -1)], -1)
    assert v15 > 0 > v1h
    # H4/D1: no weights claimed (thin sample, honest seam)
    assert candle_value("H4", [("hammer", 1)], 1) == (0.0, "")
    assert "H4" not in BIAS_WEIGHTS and "D1" not in BIAS_WEIGHTS
    # noise pattern carries nothing
    assert candle_value("M15", [("hammer", 1)], 1) == (0.0, "")


def test_qm_candle_evidence_signs():
    ev = qm_candle_evidence([("hammer", 1)], 1)
    assert ev["candle:hammer"] > 0
    ev = qm_candle_evidence([("marubozu_bullish", 1)], -1)
    assert next(iter(ev.values())) < 0  # displacement through level


def test_validity_producer_reads_entry_clock():
    from goldenswing.execution.validity import gather_evidence
    # M15 bearish engulfing completing on the last bar, short
    # setup: producer must argue for.
    rows = [(100 + i * 0.1, 101 + i * 0.1, 99 + i * 0.1,
             100.5 + i * 0.1) for i in range(10)]
    rows.append((101.0, 106.0, 100.5, 105.5))   # bullish body
    rows.append((106.0, 106.5, 100.0, 100.5))   # engulfs it
    frame = {"open": [r[0] for r in rows],
             "high": [r[1] for r in rows],
             "low": [r[2] for r in rows],
             "close": [r[3] for r in rows]}
    ctx = {"direction": -1, "level": 105.0, "atr": 5.0,
           "entry_tf": "M15", "frames": {"M15": frame},
           "price": 100.5}
    ev = {e.name: e for e in gather_evidence(ctx)}
    assert "candle_patterns" in ev
    assert ev["candle_patterns"].value > 0
