"""Per-family measurement for the GoldenSwing REAL strategy
program (the Nina bar: MFE/MAE, target-reach rates, realized
vs potential R — per family, per arm).

Pure functions over a simulated candidate list: the measurement
is computed from BAR RANGES (attainable excursion), not closes —
a target is "reached" when a bar's high/low touched it intrabar,
and MFE/MAE are the best/worst excursion the trade ever offered
while held.  Risk mirrors ``simulate_signal_v2``'s buffered-stop
risk from the ACTUAL fill (the next bar's open): the stop is the
signal's invalidation less one 0.25-ATR buffer in the trade
direction (the harness default), so the R multiples here agree
with the outcome's own ``r_net``.

A measurement is None when the outcome carries no usable risk
(a fill on the stop, a missing frame) — unmeasured, never
guessed.  Nothing here touches a broker, a journal, or a
playbook: the slices call it from their measurement scripts and
Pass 9 grading can import it.
"""
from __future__ import annotations

#: The harness's standing stop buffer (``ExitConfig.
#: stop_buffer_atr`` default) — the buffered stop the outcome's
#: own risk is measured on.
STOP_BUFFER_ATR = 0.25

#: Epsilon-risk floor: a stop distance below one cent / 1e-5 of
#: price is floating dust — it divided excursions into ~1e10 R.
MIN_RISK_ABS = 0.01
MIN_RISK_REL = 1e-5
#: R multiples beyond this are forged rows, never aggregates.
MAX_R = 1e6

_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u043a": "k", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03c1": "p",
    "\u03c4": "t", "\u03bd": "v", "\u03ba": "k", "\u03c7": "x",
})


def _norm_playbook(name: str) -> str:
    """Respelled-identity key: fullwidth/homoglyph/zero-width/
    combining/case variants of one playbook are one family —
    ``X`` vs ``Ｘ`` vs ``X\\u200b`` listed twice is one trade,
    never two samples inflating the family."""
    import re
    import unicodedata
    plain = str.__str__(name)
    s = unicodedata.normalize("NFKC", plain)
    s = "".join(c for c in s
                if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.translate(_HOMOGLYPHS).casefold()
    return re.sub(r"[\s_\-./]+", "", s)


def _harness_risk(*, fill: float, invalidation: float,
                  direction: int, atr: float) -> float | None:
    """The buffered-stop risk from the actual fill, in price
    units — ``simulate_signal_v2``'s construction (``stop0 =
    invalidation - direction * 0.25 * atr``; ``risk = (fill -
    stop0) * direction``).  None when the numbers do not form
    a risk (unreadable, non-finite, or the fill sits on the
    stop)."""
    from .harness import _dir_ok, _pos
    fill_f, inv_f, atr_f = _pos(fill), _pos(invalidation), _pos(atr)
    if fill_f is None or inv_f is None or atr_f is None \
            or not _dir_ok(direction):
        return None
    d = int(direction)
    if (fill_f - inv_f) * d <= 0:
        return None  # invalidation already through the fill
    stop0 = inv_f - d * STOP_BUFFER_ATR * atr_f
    risk = (fill_f - stop0) * d
    if risk < max(MIN_RISK_ABS, fill_f * MIN_RISK_REL):
        return None        # epsilon risk: R multiples are dust
    return float(risk)


def measure_outcome(df, cand) -> dict | None:
    """One simulated candidate's per-trade measurement.

    ``df`` is the trigger frame the outcome was simulated on;
    ``cand`` carries ``.outcome`` (a harness ``Outcome``) and
    ``.playbook``.  Returns ``{"playbook", "signal_index",
    "entry_index", "exit_index", "exit_reason", "risk",
    "mfe_r", "mae_r", "tp1_reached", "tp2_reached",
    "realized_r", "potential_r"}`` — MFE/MAE in R over the
    outcome's hold window ``[entry_index, exit_index]`` from
    bar high/low, TP reach from the signal's own first/second
    targets touched intrabar, realized R the outcome's
    ``r_net``, potential R the MFE (the best the trade ever
    offered).  None when the risk cannot be formed.
    """
    playbook = getattr(cand, "playbook", None)
    if type(playbook) is not str or not playbook.strip():
        return None        # unidentified family: unmeasured row
    oc = getattr(cand, "outcome", None)
    if oc is None:
        return None
    sig = getattr(oc, "signal", None)
    if sig is None or df is None:
        return None
    from .harness import _dir_ok, _fin, _frame_arrays, _int_ok, _targets
    entry_idx = _int_ok(getattr(oc, "entry_index", None))
    exit_idx = _int_ok(getattr(oc, "exit_index", None))
    sig_idx = _int_ok(getattr(sig, "index", None))
    realized = _fin(getattr(oc, "r_net", None))
    if entry_idx is None or exit_idx is None or sig_idx is None \
            or realized is None or not _dir_ok(sig.direction):
        return None
    d = int(sig.direction)
    hold = getattr(oc, "hold_bars", None)
    if hasattr(oc, "hold_bars") and (
            _int_ok(hold) is None or _int_ok(hold) != exit_idx - sig_idx):
        return None  # forged hold disagrees with the measured window
    if sig_idx < 0 or entry_idx != sig_idx + 1 \
            or exit_idx < entry_idx \
            or entry_idx >= len(df) or exit_idx >= len(df):
        # Fill on/before the signal bar is lookahead (the signal is
        # known at that bar's close); a stale fill bars later is
        # not the harness outcome this measures (next-bar open);
        # negative indices wrap.  None of them measure.
        return None
    if str(getattr(oc, "exit_reason", "")) not in (
            "target", "stop", "trail", "timeout", "partial"):
        return None
    # A signal stamp, when carried, must BE the signal bar's stamp
    # (a 2030 stamp measured on a 2026 frame is another signal).
    stamp = getattr(sig, "timestamp", None)
    if stamp is not None:
        import pandas as _pd
        if not isinstance(df.index, _pd.DatetimeIndex) \
                or not isinstance(stamp, _pd.Timestamp) \
                or stamp != df.index[sig_idx]:
            return None
    arrs = _frame_arrays(df)
    if arrs is None:
        return None
    opens, highs, lows, _closes, valid = arrs
    if not valid[entry_idx:exit_idx + 1].all():
        return None  # corrupt bar in the hold window: MFE/MAE unknown
    fill = float(opens[entry_idx])
    risk = _harness_risk(fill=fill,
                         invalidation=sig.invalidation,
                         direction=d, atr=sig.atr)
    if risk is None:
        return None
    # On a stop/trail exit bar the favourable extreme may post-date
    # the stop (intrabar sequence unknown): MFE/TP-reach read bars
    # BEFORE the exit bar only.  MAE keeps the exit bar — the
    # adverse excursion to the stop is guaranteed.  Banked-leg
    # flags from the simulator still count as reached.
    reason = str(oc.exit_reason)
    stop_exit = reason in ("stop", "trail")
    fav_end = exit_idx if stop_exit else exit_idx + 1
    fav_high = highs[entry_idx:fav_end]
    fav_low = lows[entry_idx:fav_end]
    # Symmetric on target/partial exits: the adverse extreme of
    # the exit bar may post-date the target fill (intrabar
    # sequence unknown), so MAE reads bars BEFORE the exit bar.
    adv_end = exit_idx if reason in ("target", "partial") \
        else exit_idx + 1
    adv_high = highs[entry_idx:adv_end]
    adv_low = lows[entry_idx:adv_end]
    if d > 0:
        mfe = float(max(0.0, (fav_high.max() - fill) / risk)) \
            if len(fav_high) else 0.0
        mae = float(max(0.0, (fill - adv_low.min()) / risk)) \
            if len(adv_low) else 0.0
    else:
        mfe = float(max(0.0, (fill - fav_low.min()) / risk)) \
            if len(fav_low) else 0.0
        mae = float(max(0.0, (adv_high.max() - fill) / risk)) \
            if len(adv_high) else 0.0
    if mfe > MAX_R or mae > MAX_R:
        return None
    # Realized R cannot exceed the best excursion the trade ever
    # offered, nor undercut the worst by more than cost/gap
    # slack: a forged r_net (999R on a 0.8R MFE) is unmeasured.
    if realized > mfe + 1e-9 or realized < -mae - 1.5:
        return None
    targets = _targets(sig, fill, d)
    if targets is None:
        return None        # pool behind/at the fill: spent setup
    tp1 = targets[0] if targets else None
    tp2 = targets[1] if len(targets) > 1 else None
    if tp1 is not None and tp2 is not None \
            and (tp2 - tp1) * d <= 0:
        return None  # unordered targets: tp2 nearer than tp1 is corrupt

    def _reached(level):
        # A wrong-side target (below a long fill) is touched by
        # construction on every bar — never "reached".
        if level is None or not len(fav_high) \
                or (level - fill) * d <= 0:
            return False
        if d > 0:
            return bool((fav_high >= level).any())
        return bool((fav_low <= level).any())

    tp1_reached, tp2_reached = _reached(tp1), _reached(tp2)
    # Banked-leg flags must be corroborated by the bars (or by
    # the planned leg price touching): a forged tp_taken on flat
    # bars inflated reach rates.  TP2 without TP1 is corrupt.
    for flag, price_attr, reached, planned in (
            ("tp1_taken", "tp1_price", tp1_reached, tp1),
            ("tp2_taken", "tp2_price", tp2_reached, tp2)):
        taken = getattr(oc, flag, False)
        if taken is True and not reached:
            # Corroboration needs the PLANNED leg: a forged leg
            # price a tick past the fill "reached" on any bar and
            # inflated reach rates.  The banked leg must sit at or
            # beyond its planned target and have traded there.
            leg = _fin(getattr(oc, price_attr, None))
            if leg is None or planned is None \
                    or (leg - planned) * d < -1e-9 \
                    or not _reached(leg):
                return None
        elif taken not in (True, False):
            return None
    if getattr(oc, "tp2_taken", False) is True \
            and getattr(oc, "tp1_taken", False) is not True:
        return None
    if tp2_reached and not tp1_reached:
        return None
    return {
        "playbook": playbook.strip(),
        "signal_index": sig_idx,
        "entry_index": entry_idx,
        "exit_index": exit_idx,
        "exit_reason": reason,
        "risk": float(risk),
        "mfe_r": mfe,
        "mae_r": mae,
        "tp1_reached": tp1_reached
            or getattr(oc, "tp1_taken", False) is True,
        "tp2_reached": tp2_reached
            or getattr(oc, "tp2_taken", False) is True,
        "realized_r": realized,
        "potential_r": mfe,
    }


def summarize_family(rows) -> dict:
    """Aggregate one family's per-trade measurements: mean
    MFE/MAE, TP1/TP2 reach rates, realized vs potential R.
    Rows with non-finite/forged measurements are unmeasured and
    excluded (a NaN MFE used to poison every mean; realized R
    above MFE, TP2 without TP1, non-bool TP flags, and R
    multiples beyond MAX_R — whose sums overflowed to inf — are
    forged geometry).  The same row object (or the same
    playbook/signal identity) listed twice is one trade, not
    two.  Empty input aggregates to zeros, never a guess."""
    import math

    from .harness import (
        _fin,
        _int_ok,
        _plain_dict,
        _plain_items,
        _vocab_key,
    )
    from .mtf12 import (
        _declared_ids,
        _id_dedupe,
        _secret_shaped,
        _trade_row_ok,
    )
    items = _plain_items(rows)
    if items is None:
        items = []  # forged/lying container: stored rows only
    clean = []
    seen_ids: set[int] = set()
    by_key: dict = {}
    by_trade_id: dict = {}
    conflicted: set = set()
    for r in items:
        if not isinstance(r, dict) or id(r) in seen_ids:
            continue
        seen_ids.add(id(r))
        r = _plain_dict(r)  # stored snapshot, no flipping get()
        if r is None or len({_vocab_key(k) for k in r}) != len(r):
            continue       # respelled twin key: ambiguous row
        if isinstance(r.get("playbook"), str) \
                and _secret_shaped(r["playbook"]):
            continue       # secret label is not a family name
        # Identity is required, exact and consistent: a row with
        # no playbook/signal/entry identity (or a respelled
        # "1" signal, entry not signal+1, exit before entry,
        # epsilon risk, junk reason) is unmeasured — absent
        # identity used to bypass dedupe and count twice.
        playbook = r.get("playbook")
        sig_idx = _int_ok(r.get("signal_index"))
        entry_idx = _int_ok(r.get("entry_index"))
        exit_idx = _int_ok(r.get("exit_index"))
        risk = _fin(r.get("risk"))
        if type(playbook) is not str or not playbook.strip() \
                or sig_idx is None or sig_idx < 0 \
                or entry_idx != sig_idx + 1 \
                or exit_idx is None or exit_idx < entry_idx \
                or exit_idx - entry_idx > 100_000 \
                or type(r.get("exit_reason")) is not str \
                or r.get("exit_reason") not in (
                    "target", "stop", "trail", "timeout", "partial") \
                or risk is None or risk < MIN_RISK_ABS:
            continue
        vals = {k: _fin(r.get(k)) for k in
                ("mfe_r", "mae_r", "realized_r", "potential_r")}
        if any(v is None or abs(v) > MAX_R for v in vals.values()):
            continue
        if vals["mfe_r"] < 0 or vals["mae_r"] < 0 \
                or vals["potential_r"] < 0 \
                or abs(vals["potential_r"] - vals["mfe_r"]) > 1e-9 \
                or vals["realized_r"] > vals["mfe_r"] + 1e-9 \
                or vals["realized_r"] < -vals["mae_r"] - 1.5 \
                or not isinstance(r.get("tp1_reached"), bool) \
                or not isinstance(r.get("tp2_reached"), bool) \
                or (r["tp2_reached"] and not r["tp1_reached"]) \
                or (r["tp1_reached"] and vals["mfe_r"] <= 1e-6) \
                or (r["exit_reason"] in ("target", "partial")
                    and (vals["mfe_r"] <= 1e-9
                         or vals["realized_r"] < -1.0)) \
                or (r["exit_reason"] == "stop"
                    and (vals["mae_r"] < 0.5
                         or vals["realized_r"] > 0.5)):
            # TP/target claims on zero MFE, a target exit at
            # -1.4R, and a stop that never fell are forged
            # geometry, not measurements (bt10b).
            continue
        if not _trade_row_ok(r, vals["realized_r"]):
            # Open/foreign/future/result-label dress (data13b):
            # the shared row facts, judged on realized R.
            continue
        # Dedupe registers only measurable rows: a junk first
        # copy poisoned the honest trade (bt9b).
        key = (_norm_playbook(playbook), sig_idx, entry_idx)
        sig = (exit_idx, r["exit_reason"], risk,
               vals["mfe_r"], vals["mae_r"], vals["realized_r"],
               r["tp1_reached"], r["tp2_reached"])
        if key in by_key:
            if by_key[key] != sig:
                conflicted.add(key)   # disagree: neither counts
            _id_dedupe(by_trade_id, _declared_ids(r), key, sig[1:],
                       conflicted)
            continue
        by_key[key] = sig
        if _id_dedupe(by_trade_id, _declared_ids(r), key, sig[1:],
                      conflicted):
            continue       # one declared id, listed twice
        clean.append((key, {**vals,
                      "tp1_reached": r["tp1_reached"],
                      "tp2_reached": r["tp2_reached"]}))
    clean = [row for key, row in clean if key not in conflicted]
    n = len(clean)
    if n == 0:
        return {"n": 0, "mean_mfe_r": 0.0, "mean_mae_r": 0.0,
                "tp1_reach": 0.0, "tp2_reach": 0.0,
                "realized_r": 0.0, "potential_r": 0.0}
    return {
        "n": n,
        "mean_mfe_r": math.fsum(r["mfe_r"] for r in clean) / n,
        "mean_mae_r": math.fsum(r["mae_r"] for r in clean) / n,
        "tp1_reach": sum(1 for r in clean if r["tp1_reached"]) / n,
        "tp2_reach": sum(1 for r in clean if r["tp2_reached"]) / n,
        "realized_r": math.fsum(r["realized_r"] for r in clean),
        "potential_r": math.fsum(r["potential_r"] for r in clean),
    }
