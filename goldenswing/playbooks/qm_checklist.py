"""QM checklist as sequenced conviction evidence (owner-shared
"Market structure+quasi level" checklist, 2026-12-12, measured
2026-12-12 on the real MT5 export — see
``~/workspace/gs-qm-checklist-verify/LANE_RECORD.md`` and
``scripts/qm_checklist_replay.py``).

The checklist stages unfold in sequence — head sweep -> BOS close
beyond the neckline -> displacement character -> return to the
quasi (QM) level -> rejection confirmation at the level — and each
stage contributes weighted evidence to a conviction score.  It is
NOT a simultaneous gate list, and nothing expires by bar count:
wait time enters as approach-character evidence (a fast return is
a different setup from a slow drift back), never as a kill clock.

Measured verdicts behind the weights (M15/M5, spread $0.24,
non-overlap, both halves):
- Rejection candle at the touch bar is the dominant evidence
  (M15 +0.696R n=99, M5 +0.509R n=281, both halves positive) —
  but it is POST-FILL evidence: the resting limit fills intrabar
  before the close is known, and a confirmation entry at the next
  open destroys the edge (M15 -0.072R, M5 -0.092R).  It therefore
  modulates conviction/score, never gates the fill.
- H4 level proximity earns on both clocks; HTF (H4+H1 SMA50)
  agreement earns mildly on M15, neutral on M5 (QM is a reversal;
  HTF agreement is not definitional).
- Sweep head earns on M5, neutral on M15.
- Displacement break body >= 1 ATR does NOT earn (M5 inverted:
  -0.082R with vs +0.323R without) — kept as recorded evidence
  with a small negative weight on M5 only via ``disp_weight``.
- Target >= 2R earns on M15; the 1.5R floor stands.
- Asia session is POSITIVE on both clocks — "avoid dead Asia"
  is rejected on this data; session is weak evidence only.
- News: the runner's NewsCalendar already pauses entries in
  high-impact windows; historical calendar data is not in the
  export, so no news weight is claimed here (honest seam).
- Daily loss limit: owner ruling 2026-10-23 removed daily caps
  (15% drawdown is the sole hard halt) — not reintroduced.

Conviction >= 2 matched the clock-expiry expectancy on M15 with
~2x the trades and total R, and beat it on M5 at >= 3.  The score
is evidence for judgment/desk and a bounded score modulation —
never a hard gate in this module.
"""
from __future__ import annotations

import unicodedata

import numpy as np

from .common import _float_array
from .signal_sanity import secret_shaped

#: Pre-declared evidence weights (see module docstring for the
#: measured basis; not fitted per-threshold).
WEIGHTS = {
    "sweep_head": 1.0,
    "no_sweep_head": -0.5,
    "displacement_break": 0.0,   # measured non-earning; recorded
    "fvg_break_leg": 0.5,
    "rejection_candle": 1.5,
    "htf_agree": 1.0,
    "htf_against": -1.0,
    "h4_level": 1.0,
    "target_2r": 1.0,
    "fast_return": 1.5,          # wait <= 4 bars: approach character
    "slow_return": -1.0,         # wait > 16 bars
    "session_overlap_asia": 0.5,
    "session_ny_london": -0.5,
}


#: Canonical DST-aware session names -> checklist vocabulary.
#: Winter identity: asia 00-07, london 07-12, overlap 12-16,
#: ny 16-21, offhours 21-24 UTC (the measured basis); summer
#: boundaries follow each exchange's wall clock instead of
#: firing an hour late (qm-dst lane, measured on the export).
_SESSION_NAMES = {"newyork": "ny", "off": "offhours"}


def _session_of(timestamp) -> str | None:
    """DST-aware session for a touch timestamp (naive == UTC);
    degenerate input abstains (None), never a guessed bucket."""
    try:
        import datetime as _dt

        import pandas as _pd
        if not isinstance(timestamp, _dt.datetime) \
                or timestamp is _pd.NaT or _pd.isna(timestamp):
            return None
        from ..reader.session_timeframes import session_of
        name = session_of(timestamp)[0]
    except Exception:  # noqa: BLE001 - evidence abstains
        return None
    if name in (None, "unknown"):
        return None
    return _SESSION_NAMES.get(name, name)


def checklist_evidence(touch, o, h, l, c, *, timestamp=None,
                       htf_bias: int = 0, h4_level: bool = False) -> dict:
    """Evidence + conviction for one QM touch.

    ``touch`` is a ``qm_m5._Touch``; ``o/h/l/c`` are the native
    frame arrays.  ``htf_bias`` is +1/-1/0 for H4+H1 agreement
    with the touch direction (caller-computed, causal);
    ``h4_level`` marks QM-level proximity to an H4 swing.
    Pure: no I/O, no state, no expiry.
    """
    # Forged/respelled facts abstain (play7b/play9b): exact
    # direction, ordered in-frame indices, tags as a real
    # sequence, finite positive level/target, equal-length
    # finite price arrays.  Junk abstains, never raises.
    abstain = {"conviction": 0.0, "evidence": {},
               "wait_bars": 0, "session": None, "rejection": False}
    # Exact price arrays only (round13): masked/subclass/
    # generator/string arrays answer per read or are
    # exhausted by their first reader — absent evidence.
    arrays = [_float_array(x) for x in (o, h, l, c)]
    if any(a is None for a in arrays) \
            or len({len(a) for a in arrays}) != 1:
        return abstain
    o, h, l, c = arrays
    if not all(np.all(np.isfinite(a)) and np.all(a > 0)
               for a in (o, h, l, c)) \
            or not np.all(h >= np.maximum(o, c)) \
            or not np.all(l <= np.minimum(o, c)):
        # Inverted/impossible bars mint no conviction (round10).
        return abstain
    d = getattr(touch, "direction", None)
    d = d if type(d) is int and d in (-1, 1) else 0
    ti = getattr(touch, "touch_index", None)
    bi = getattr(touch, "break_index", None)
    tags = getattr(touch, "tags", None)
    # Exact text tags only: an evil element whose __eq__ answers
    # every stage name minted sweep+displacement evidence.
    tags = [t for t in tags if type(t) is str] \
        if type(tags) in (list, tuple) else []
    if any(
                secret_shaped(t)
                or any(unicodedata.category(ch) in
                       ("Cc", "Cf", "Zl", "Zp") for ch in t)
                for t in tags):
        # Credential/format-dress tag beside honest stages
        # (round13): forged facts abstain whole.
        return abstain
    qm_level = getattr(touch, "qm_level", None)
    target_r = getattr(touch, "target_r", None)
    ev: dict[str, float] = {}
    if d == 0 or type(ti) is not int or type(bi) is not int \
            or not -100000 <= bi < ti < len(c) \
            or type(qm_level) not in (int, float) \
            or not 0 < qm_level <= 10 ** 7 \
            or type(target_r) not in (int, float) \
            or not 0 <= target_r <= 100.0 \
            or not 0.5 * c[ti] <= qm_level <= 2.0 * c[ti]:
        # A foreign-scale QM level beside gold bars is not
        # this touch's level (round10).
        return abstain
    # Local scale coherence (round13): every bar in the
    # evidence window (break leg through touch) shares the
    # level's scale — a foreign touch bar with a matching
    # foreign level, or a foreign bar in the break leg,
    # minted conviction beside gold bars.
    _p2_raw = getattr(touch, "p2_index", None)
    _lo = _p2_raw if type(_p2_raw) is int \
        and 0 <= _p2_raw <= bi else bi
    _win = slice(max(0, _lo), ti + 1)
    if any(bool(np.any(a[_win] < qm_level * 0.5)
                or np.any(a[_win] > qm_level * 2.0))
           for a in (o, h, l, c)):
        return abstain
    if "sweep_head" in tags:
        ev["sweep_head"] = WEIGHTS["sweep_head"]
    else:
        ev["no_sweep_head"] = WEIGHTS["no_sweep_head"]
    if "displacement_break" in tags:
        ev["displacement_break"] = WEIGHTS["displacement_break"]
    # FVG in the break leg (p2 -> break), 3-bar gap in direction.
    _p2 = getattr(touch, "p2_index", None)
    p2 = _p2 if type(_p2) is int and 0 <= _p2 <= bi else bi
    for k in range(p2 + 2, bi + 1):
        if (d == -1 and h[k] < l[k - 2]) or (d == 1 and l[k] > h[k - 2]):
            ev["fvg_break_leg"] = WEIGHTS["fvg_break_leg"]
            break
    # Rejection candle at the touch bar: wick into the quasi level,
    # close away from it, wick larger than body.
    if 0 <= ti < len(c):
        body = abs(c[ti] - o[ti])
        if d == -1:
            rej = (h[ti] >= qm_level and c[ti] < qm_level
                   and (h[ti] - max(o[ti], c[ti])) > body)
        else:
            rej = (l[ti] <= qm_level and c[ti] > qm_level
                   and (min(o[ti], c[ti]) - l[ti]) > body)
        if rej:
            ev["rejection_candle"] = WEIGHTS["rejection_candle"]
    if type(htf_bias) is int and htf_bias == d:
        ev["htf_agree"] = WEIGHTS["htf_agree"]
    elif type(htf_bias) is int and htf_bias == -d:
        ev["htf_against"] = WEIGHTS["htf_against"]
    if h4_level is True:
        ev["h4_level"] = WEIGHTS["h4_level"]
    if np.isfinite(target_r) and target_r >= 2.0:
        ev["target_2r"] = WEIGHTS["target_2r"]
    wait = ti - bi
    if wait <= 4:
        ev["fast_return"] = WEIGHTS["fast_return"]
    elif wait > 16:
        ev["slow_return"] = WEIGHTS["slow_return"]
    session = _session_of(timestamp) if timestamp is not None else None
    # Candlestick evidence at the touch bar (measured QM
    # weights, live/candle_evidence.py): hammer/shooting-star/
    # engulfing/harami aligned argue for; marubozu through the
    # quasi level argues against.  Evidence, never a gate.
    if 0 <= ti < len(c):
        try:
            from ..live.candle_evidence import qm_candle_evidence
            from ..live.candle_taxonomy import patterns_at
            atr_proxy = float(np.mean([
                max(h[k] - l[k], abs(h[k] - c[k - 1]),
                    abs(l[k] - c[k - 1]))
                for k in range(max(1, ti - 13), ti + 1)])) \
                if ti >= 1 else 0.0
            ev.update(qm_candle_evidence(
                patterns_at(o, h, l, c, atr_proxy, ti), d))
        except Exception:  # noqa: BLE001,S110 — evidence abstains
            pass
    if session in ("overlap", "asia"):
        ev["session_overlap_asia"] = WEIGHTS["session_overlap_asia"]
    elif session in ("ny", "london"):
        ev["session_ny_london"] = WEIGHTS["session_ny_london"]
    return {
        "conviction": float(sum(ev.values())),
        "evidence": ev,
        "wait_bars": int(wait),
        "session": session,
        "rejection": "rejection_candle" in ev,
    }


def conviction_score_delta(conviction: float) -> float:
    """Bounded base-score modulation from conviction: +-6 points,
    2 points per conviction unit.  Evidence, never a gate."""
    # Junk conviction is no evidence (0), never a NaN score:
    # np.clip(NaN) is NaN and poisoned the QM signal score.
    if type(conviction) not in (int, float) \
            or abs(conviction) > 1e6 \
            or not np.isfinite(conviction):
        return 0.0
    return float(np.clip(2.0 * conviction, -6.0, 6.0))
