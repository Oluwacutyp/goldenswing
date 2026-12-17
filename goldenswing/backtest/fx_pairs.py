"""Owner pairs method, measured-ready on FX exports.

The pipeline the owner unblocks by sending /export_fx ZIPs:
ZIP/dir -> fx_ingest canonical frames -> per-symbol validation ->
owner-method triggers (200/50 SMA direction H4/H1/M15, fade-H4
unless key level, SMC break-retest/FVG/iFVG/breaker, fib 61.8
continuation, entry after M5 structure + confirmation candle) ->
framework tables charged the pair's OWN measured median spread.

Spread discipline: a symbol whose spread_price is unknown is
REFUSED by name — never charged gold's $0.24, never assumed free.
A symbol missing any method TF is refused by name with the TFs it
has.  Nothing here registers a playbook; measurement first.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.backtest.fx_ingest import (
    _clean_numeric,
    _plain_columns,
    load_export_fx,
    normalize_symbol,
    to_replay_frame,
    validate_frame,
)
from goldenswing.playbooks.owner_method import (
    asof_dir,
    confirmation_candle,
    direction_series,
    gen_triggers,
    key_level,
    session,
    simulate,
    stats,
)

METHOD_TFS = ("M5", "M15", "H1", "H4")
KINDS = ["fib", "break_retest", "fvg", "ifvg", "breaker"]
FRAMEWORKS = ["none", "h1_m15", "follow_h4", "fade_h4",
              "fade_h4_key", "all_align"]


def _framework_ok(row: dict, name: str) -> bool:
    d = row["dir"]
    if name == "none":
        return True
    if name == "h1_m15":
        return row["h1"] == d and row["m15d"] == d
    if name == "follow_h4":
        return row["h4"] == d and row["h1"] == d
    if name == "fade_h4":
        return row["h4"] == -d and row["h1"] == d and row["m15d"] == d
    if name == "fade_h4_key":
        if row["key"]:
            return row["h4"] == d and row["h1"] == d
        return row["h4"] == -d and row["h1"] == d and row["m15d"] == d
    if name == "all_align":
        return row["h4"] == d and row["h1"] == d and row["m15d"] == d
    raise ValueError(name)


def measure_symbol(symbol: str, per_tf: dict) -> dict:
    """One pair's method tables from canonical frames, or a named
    refusal.  Pure measurement; no registration, no live wire."""
    # Symbol identity: exact canonical pair only — a respelled/
    # forged label must not wear another pair's tables.
    try:
        canonical, broker = normalize_symbol(symbol)
    except (TypeError, ValueError):
        canonical = broker = None
    if canonical != symbol or broker != symbol:
        return {"symbol": symbol if type(symbol) is str else None,
                "refused": "symbol is not an exact canonical pair"}
    # Exact plain dict, snapshotted once (deep copies): a lying
    # dict subclass serving honest frames to validation and
    # forged frames to replay (TOCTOU) is refused, and caller
    # mutation after validation cannot reach replay.
    if type(per_tf) is not dict:
        return {"symbol": symbol,
                "refused": "per_tf is not a plain dict of frames"}
    unknown = [tf for tf in per_tf if tf not in METHOD_TFS]
    if unknown:
        return {"symbol": symbol, "refused":
                f"unknown timeframe frame {unknown[0]!r}"}
    supplied = [per_tf[tf] for tf in METHOD_TFS if tf in per_tf]
    if len({id(f) for f in supplied}) != len(supplied):
        return {"symbol": symbol, "refused":
                "same frame object supplied for multiple TFs"}
    snapshot = {}
    for tf in METHOD_TFS:
        if tf in per_tf:
            frame = per_tf[tf]
            if not isinstance(frame, pd.DataFrame):
                return {"symbol": symbol, "refused":
                        "per_tf frames must be DataFrames"}
            # Stored-record snapshot (bt8c): a subclass copy()
            # flipping spread/prices must not forge the tape
            # validation and replay then agree on.
            snapshot[tf] = _plain_columns(frame)
    missing = [tf for tf in METHOD_TFS if tf not in snapshot]
    if missing:
        return {"symbol": symbol, "refused":
                f"missing method TFs {missing}; "
                f"has {sorted(str(k) for k in per_tf)}"}
    per_tf = snapshot
    validation = {tf: validate_frame(per_tf[tf], tf)
                  for tf in METHOD_TFS}
    bad = [tf for tf, v in validation.items() if not v["ok"]]
    spread = validation["M15"]["median_spread_price"]
    if bad:
        # Name the exact guard(s): a generic "validation failed"
        # hid the spread-unknown refusal behind the spread-
        # coverage reason (battery45) — every refusal names why.
        why = "; ".join(
            f"{tf}: {validation[tf].get('why', 'invalid')}"
            for tf in bad)
        prefix = ""
        if spread is None or not np.isfinite(spread) or spread <= 0:
            prefix = ("spread unknown (no measured spread_price); "
                      "never assumed; ")
        return {"symbol": symbol, "refused":
                f"{prefix}frame validation failed {bad}: {why}",
                "validation": validation}
    if spread is None or not np.isfinite(spread) or spread <= 0:
        return {"symbol": symbol, "refused":
                "spread unknown (no measured spread_price); "
                "never assumed", "validation": validation}

    frames = {tf: to_replay_frame(per_tf[tf]) for tf in METHOD_TFS}
    m15, m5, h1, h4 = (frames[tf] for tf in ("M15", "M5", "H1", "H4"))
    # Sub-point dust spread (bt8c): a median spread six orders
    # below price is not a measured cost, it is a fake near-free
    # trade (EURUSD point alone is ~1e-5 of price).
    _closes = _clean_numeric(m15["close"])
    _closes = _closes[np.isfinite(_closes) & (_closes > 0)]
    if len(_closes) and float(spread) <= float(_closes.median()) * 1e-6:
        return {"symbol": symbol, "refused":
                "spread unknown (median spread is sub-point dust); "
                "never assumed", "validation": validation}
    trig, bos_by_m15 = gen_triggers(m15, m5)
    d_h4 = asof_dir(h4, direction_series(h4), "H4", m15["time"])
    d_h1 = asof_dir(h1, direction_series(h1), "H1", m15["time"])
    d_m15 = direction_series(m15)
    at_key = key_level(h4, m15["time"], m15["close"].to_numpy(float))

    rows = []
    for t in trig:
        sim = simulate(m15, t, spread=float(spread))
        if sim is None:
            continue
        i = t.index
        struct = False
        for k in range(i, max(-1, i - 4), -1):
            ev = bos_by_m15.get(k, [])
            if t.direction in ev:
                struct = True
                break
            if -t.direction in ev:
                break
        rows.append({
            **sim, "kind": t.kind, "dir": t.direction, "idx": i,
            "time": str(m15["time"].iloc[i]),
            "session": session(m15["time"].iloc[i].hour),
            "confirm": confirmation_candle(m15, i, t.direction),
            "struct": struct, "h4": int(d_h4[i]), "h1": int(d_h1[i]),
            "m15d": int(d_m15[i]), "key": bool(at_key[i]),
        })
    rows.sort(key=lambda x: x["idx"])

    def nonoverlap(rs):
        taken, until = [], -1
        for r in rs:
            if r["idx"] > until:
                taken.append(r)
                until = r["exit"]
        return stats(taken)

    return {
        "symbol": symbol,
        "spread_price": float(spread),
        "validation": validation,
        "triggers": len(rows),
        "span": [rows[0]["time"], rows[-1]["time"]] if rows else [],
        "by_kind_raw": {k: stats([r for r in rows
                                  if r["kind"] == k]) for k in KINDS},
        "framework": {f: stats([r for r in rows
                                if _framework_ok(r, f)])
                      for f in FRAMEWORKS},
        "framework_confirm_struct": {
            f: stats([r for r in rows if _framework_ok(r, f)
                      and r["confirm"] and r["struct"]])
            for f in FRAMEWORKS},
        "nonoverlap": {f: nonoverlap([r for r in rows
                                      if _framework_ok(r, f)])
                       for f in FRAMEWORKS},
    }


def measure_export(path) -> dict:
    """An /export_fx ZIP (or extracted dir) -> per-symbol tables.
    Symbols in the manifest with no frames are named, not dropped."""
    frames, manifest = load_export_fx(path)
    out = {}
    for symbol in manifest["symbols"]:
        if symbol not in frames:
            out[symbol] = {"symbol": symbol, "refused":
                           "no bars in export (manifest count 0)"}
        else:
            out[symbol] = measure_symbol(symbol, frames[symbol])
    return {"manifest_kind": manifest.get("kind"),
            "symbols": out}
