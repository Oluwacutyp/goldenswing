"""Replay the order-block case: three entry variants on the Dec 2-3,
2026 fixture AND on a larger independent sample.

The variants (owner case 2026-12-11):
  first_touch — enter on the first retracement into the OB, no
    confirmation.  The old default.
  confirmation — wait for a lower-TF confirmation at the zone; no
    confirmation, no trade.  (In the sample replay the confirmation
    is proxied by a confirming H1 close in the direction — the
    export has no per-bar lower-TF confirmation flag; the proxy is
    documented, not hidden.)
  reclaim — after an H1 close through invalidation, wait for a
    reclaim (close back inside) and enter the sweep+reclaim
    candidate as a NEW trade with its own entry/stop/risk.

Metrics per variant: MAE / MFE (in ATR), stop-before-target
(fraction), invalidation (fraction), reclaim (fraction),
expectancy (mean R).  The fixture alone never decides the rule —
the sample is the measurement; the fixture is the regression.
"""

from __future__ import annotations

import os

from ..playbooks.order_block import OB_MAX_AGE
from .consolidated_desk import SetupLifecycle

#: The independent sample window (holdout — outside the Dec 2-3
#: case).  The fixture is the regression; this window is the
#: measurement.
SAMPLE_START = "2026-01-01"
SAMPLE_END = "2026-06-30"

EXPORT_DIR = "/home/hatch/workspace/gs-mt5-export-20261210"


def _variant_outcome(bars, *, entry, invalidation, broker_stop,
                     target, direction=1):
    """One trade's outcome over ``bars`` (live broker semantics).

    Stop first (intraday), then a close through invalidation, then
    the target.  Returns {"reason", "r", "mae_atr", "mfe_atr"}
    where MAE/MFE are measured in ATR units from the entry.
    """
    risk = (entry - broker_stop) * direction
    if risk <= 0:
        return {"reason": "open", "r": 0.0, "mae_atr": 0.0,
                "mfe_atr": 0.0}
    mae = 0.0
    mfe = 0.0
    for bar in bars:
        low = float(bar["low"])
        high = float(bar["high"])
        close = float(bar["close"])
        atr = float(bar.get("atr") or 0.0) or 1.0
        if direction == 1:
            mae = max(mae, (entry - low) / atr)
            mfe = max(mfe, (high - entry) / atr)
            if low <= broker_stop:
                return {"reason": "stop", "r": -1.0, "mae_atr": mae,
                        "mfe_atr": mfe}
            if close < invalidation:
                return {"reason": "invalidation",
                        "r": (close - entry) / risk,
                        "mae_atr": mae, "mfe_atr": mfe}
            if high >= target:
                return {"reason": "target",
                        "r": (target - entry) / risk,
                        "mae_atr": mae, "mfe_atr": mfe}
        else:
            mae = max(mae, (high - entry) / atr)
            mfe = max(mfe, (entry - low) / atr)
            if high >= broker_stop:
                return {"reason": "stop", "r": -1.0, "mae_atr": mae,
                        "mfe_atr": mfe}
            if close > invalidation:
                return {"reason": "invalidation",
                        "r": (entry - close) / risk,
                        "mae_atr": mae, "mfe_atr": mfe}
            if low <= target:
                return {"reason": "target",
                        "r": (entry - target) / risk,
                        "mae_atr": mae, "mfe_atr": mfe}
    return {"reason": "open", "r": 0.0, "mae_atr": mae,
            "mfe_atr": mfe}


def replay_variants(bars, *, entry, invalidation, broker_stop,
                    target, atr=0.0, direction=1):
    """The three entry variants on one bar sequence (the fixture).

    ``bars`` are H1 dicts (open/high/low/close, optional
    "confirmed" flag for a lower-TF confirmation).  Returns
    {"first_touch", "confirmation", "reclaim"} — each
    {"reason", "r"}.
    """
    bars = [dict(b) for b in bars]
    for b in bars:
        b.setdefault("atr", atr)
    # first_touch: enter on the first bar, walk the rest.
    ft = _variant_outcome(
        bars[1:], entry=entry, invalidation=invalidation,
        broker_stop=broker_stop, target=target, direction=direction)
    # confirmation: only enter when a bar carries a lower-TF
    # confirmation before any invalidation.  No confirmation in
    # the fixture -> no trade (0R, no loss).
    conf = {"reason": "no_confirmation", "r": 0.0}
    for i, b in enumerate(bars):
        if b.get("confirmed"):
            conf = _variant_outcome(
                bars[i + 1:], entry=entry, invalidation=invalidation,
                broker_stop=broker_stop, target=target,
                direction=direction)
            break
        # An invalidation close before any confirmation ends the
        # wait — the setup is dead, not entered late.
        if direction == 1 and float(b["close"]) < invalidation:
            break
        if direction == -1 and float(b["close"]) > invalidation:
            break
    # reclaim: after the invalidation close, wait for a reclaim
    # (close back inside), then enter the sweep+reclaim candidate
    # as a NEW trade with its own entry/stop/risk.
    rec = {"reason": "no_reclaim", "r": 0.0}
    lc = SetupLifecycle(
        setup_id="replay", playbook="order_block",
        direction=direction, entry=entry, invalidation=invalidation,
        broker_stop=broker_stop, target=target,
        ob_top=entry if direction == 1 else invalidation,
        ob_bottom=invalidation if direction == 1 else entry,
        atr=atr)
    for i, b in enumerate(bars):
        lc.on_bar(b)
        if lc.state == "INVALIDATED":
            cand = lc.reclaim_candidate(b)
            if cand is not None:
                rec = _variant_outcome(
                    bars[i + 1:], entry=cand["entry"],
                    invalidation=cand["invalidation"],
                    broker_stop=cand["stop"],
                    target=cand["target"], direction=direction)
                break
    return {"first_touch": {"reason": ft["reason"], "r": ft["r"]},
            "confirmation": {"reason": conf["reason"], "r": conf["r"]},
            "reclaim": {"reason": rec["reason"], "r": rec["r"]}}


def replay_sample() -> dict:
    """The three variants on real H1 OB setups, Jan-Jun 2026.

    The independent sample: every order_block setup in the window,
    each variant replayed with the setup's own entry / invalidation
    / buffered broker stop / target.  Returns the per-variant
    metrics (MAE/MFE in ATR, stop-before-target, invalidation,
    reclaim, expectancy) and the setup count.
    """
    import pandas as pd

    from ..playbooks.order_block import _arrays, _Engine

    path = os.path.join(EXPORT_DIR, "mt5-H1-20251201-20261210.csv")
    h1 = pd.read_csv(path, parse_dates=["time"]).set_index("time")
    w = h1[(h1.index >= SAMPLE_START) & (h1.index < "2026-07-01")]
    o, h, l, c = _arrays(w)
    eng = _Engine()
    setups = []
    for t in range(len(o)):
        for s in eng.process(o, h, l, c, t, collect=True):
            setups.append((t, s))
    per_variant: dict[str, list[dict]] = {
        "first_touch": [], "confirmation": [], "reclaim": []}
    # Setup-level reclaim fact (the market's behaviour, not a
    # variant's): after an H1 close through invalidation, did a
    # later H1 close come back inside?  Computed once per setup
    # and shared by the variants — it is not a variant outcome.
    reclaim_count = 0
    for t, s in setups:
        d = s["direction"]
        bars = []
        for k in range(t, min(t + OB_MAX_AGE + 1, len(c))):
            bars.append({"open": float(o[k]), "high": float(h[k]),
                         "low": float(l[k]), "close": float(c[k]),
                         "atr": float(s["atr"])})
        # Setup-level reclaim: an invalidation close followed by a
        # reclaim close (back inside) later in the window.
        _invalidated = False
        _reclaimed = False
        for b in bars[1:]:
            if d == 1 and float(b["close"]) < s["invalidation"] or d == -1 and float(b["close"]) > s["invalidation"]:
                _invalidated = True
            elif _invalidated:
                if d == 1 and float(b["close"]) >= s["invalidation"]:
                    _reclaimed = True
                if d == -1 and float(b["close"]) <= s["invalidation"]:
                    _reclaimed = True
        if _reclaimed:
            reclaim_count += 1
        # first_touch: the setup's own entry/stop/target.
        ft = _variant_outcome(
            bars[1:], entry=s["entry"],
            invalidation=s["invalidation"], broker_stop=s["stop"],
            target=s["target"], direction=d)
        per_variant["first_touch"].append(ft)
        # confirmation: a confirming H1 close in the direction
        # (proxy for the lower-TF confirmation) before invalidation.
        conf = {"reason": "no_confirmation", "r": 0.0,
                "mae_atr": 0.0, "mfe_atr": 0.0}
        for i, b in enumerate(bars):
            if d == 1 and float(b["close"]) > s["entry"]:
                conf = _variant_outcome(
                    bars[i + 1:], entry=s["entry"],
                    invalidation=s["invalidation"],
                    broker_stop=s["stop"], target=s["target"],
                    direction=d)
                break
            if d == -1 and float(b["close"]) < s["entry"]:
                conf = _variant_outcome(
                    bars[i + 1:], entry=s["entry"],
                    invalidation=s["invalidation"],
                    broker_stop=s["stop"], target=s["target"],
                    direction=d)
                break
            if d == 1 and float(b["close"]) < s["invalidation"]:
                break
            if d == -1 and float(b["close"]) > s["invalidation"]:
                break
        per_variant["confirmation"].append(conf)
        # reclaim: after the invalidation close, a reclaim close
        # re-enters as a NEW candidate (sweep low - buffer stop).
        rec = {"reason": "no_reclaim", "r": 0.0,
               "mae_atr": 0.0, "mfe_atr": 0.0}
        lc = SetupLifecycle(
            setup_id="sample", playbook="order_block", direction=d,
            entry=s["entry"], invalidation=s["invalidation"],
            broker_stop=s["stop"], target=s["target"],
            ob_top=s["ob_top"], ob_bottom=s["ob_bottom"],
            atr=float(s["atr"]))
        for i, b in enumerate(bars):
            lc.on_bar(b)
            if lc.state == "INVALIDATED":
                cand = lc.reclaim_candidate(b)
                if cand is not None:
                    rec = _variant_outcome(
                        bars[i + 1:], entry=cand["entry"],
                        invalidation=cand["invalidation"],
                        broker_stop=cand["stop"],
                        target=cand["target"], direction=d)
                    break
        per_variant["reclaim"].append(rec)
    out: dict = {
        "n_setups": len(setups),
        "window": f"{SAMPLE_START}/{SAMPLE_END}",
    }
    # The setup-level reclaim fraction (shared market fact).
    _reclaim_frac = (reclaim_count / len(setups)
                     if setups else 0.0)
    for name, rows in per_variant.items():
        n = len(rows)
        rs = [r["r"] for r in rows]
        out[name] = {
            "mae_atr": (sum(r["mae_atr"] for r in rows) / n if n
                        else 0.0),
            "mfe_atr": (sum(r["mfe_atr"] for r in rows) / n if n
                        else 0.0),
            "stop_before_target": (
                sum(1 for r in rows if r["reason"] == "stop") / n
                if n else 0.0),
            "invalidation": (
                sum(1 for r in rows
                    if r["reason"] == "invalidation") / n
                if n else 0.0),
            "reclaim": _reclaim_frac,
            "expectancy": (sum(rs) / n if n else 0.0),
        }
    return out
