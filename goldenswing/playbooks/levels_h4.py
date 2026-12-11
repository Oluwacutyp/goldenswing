"""Levels H4 SUP Buy M15 — the reference bot's "Levels H4 SUP Buy
M15" (one of the six strategies of GOLDHUNTER API | BLACK LABEL),
built by the consolidated-desk lane (owner order 2026-12-11).

The strategy: H4 support levels (confirmed H4 swing lows, read by
:mod:`goldenswing.live.levels`) with the M15 entry — a buy when an
M15 bar touches an H4 support and closes above it (a hold).  Longs
only ("SUP Buy"): a level that breaks (M15 close below it) is not
a trade, it is a broken level.

Entry / stop / targets:
- Entry: the M15 hold bar's close.
- Stop: below the H4 support by 0.25 ATR (M15 ATR(14)) — the same
  stop-buffer shape the QM family uses (0.25 ATR beyond the
  structure point).
- TP1: entry + 1.5R (the desk's 1.50R floor — the owner-rejected
  geometry was a 0.94R first target against a 2.6-point stop), TP2:
  entry + 2.0R.

One signal per (level, H4 bar): the level is constant within an H4
bar, so a second touch on the same level before the next H4 bar
closes is the same opportunity, not a new one.  This is a dedupe,
not a filter — the opportunity is recorded once.

The playbook is LIVE on the demo (owner directive 2026-10-22, and
the no-shadow order 2026-12-10): unmeasured — forward live-demo
performance is the measurement.  It is evaluated on its native
M15 route (:meth:`_run_levels_h4` in the MT5 runner) over the real
M15 frame with the real H4 frame threaded via
:meth:`set_formation` — never fed H1 bars by the roster.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..backtest.harness import simulate_signal_v2
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live import levels as _lv
from ..live.trend_momentum import last_formation_bar
from .base import Candidate, EngineContext, Playbook

FORMATION_TF = "H4"
TRIGGER_TF = "M15"

#: Stop buffer below the support (M15 ATR) — the QM family's
#: 0.25 ATR beyond the structure point.
STOP_BUFFER_ATR = 0.25
#: Touch tolerance at the level (M15 ATR) — the same 0.05 ATR the
#: H4 level read uses for a test.
TOUCH_TOL_ATR = 0.05
#: ATR length for the M15 stop/touch read.
ATR_N = 14
#: Base score for a confirmed hold (the QM family's base_score and
#: the GoldenSignal.is_golden threshold: 60.0 = qualifying setup).
#: Unmeasured — forward live-demo performance is the measurement.
BASE_SCORE = 60.0


class LevelsH4SupBuyPlaybook(Playbook):
    """H4 support buy on the M15 trigger.  Longs only."""

    name = "levels_h4_sup_buy"
    description = (
        "H4 support buy on M15: a confirmed H4 swing-low support, "
        "entered on the M15 bar that touches it and closes above it "
        "(a hold); stop below the level by 0.25 ATR, TP1 1.5R, TP2 2.0R"
    )
    live = True  # LIVE on the demo (owner directive 2026-10-22):
    # unmeasured — forward live-demo performance is the measurement.
    live_threshold = 0.0  # every qualifying hold is graded
    context_description = (
        "UNVALIDATED (no backtest, no win rate, no context map yet). "
        "H4 support (confirmed swing low, swing_n=3) + M15 hold "
        "(touch within 0.05 ATR, close above the level). Longs only. "
        "Session-agnostic UNTIL measured — timezone/session mapping "
        "is a separate task and must not be assumed here. "
        "EXECUTION (consolidated desk, 2026-12-11): the MT5 runner "
        "evaluates this playbook on its native M15 route "
        "(_run_levels_h4) over the real M15 frame with the real H4 "
        "frame threaded via set_formation — it is NOT fed H1 bars "
        "by the roster."
    )
    #: Session-agnostic until measured (timezone mapping is Task 2).
    session_scope = "any"
    #: No measured context map yet — fires everywhere, no map bonuses.
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
    regime_scope = "both"

    def __init__(self) -> None:
        self._processed = -1  # last TRIGGER bar scanned
        # Threaded by the runner per scan (the auction set_formation
        # idiom).  No formation frame = honestly produces nothing.
        self._formation_tf = FORMATION_TF
        self._formation_frame = None
        # (level price, H4 bar) already signalled — one signal per
        # (level, H4 bar): a repeat touch before the next H4 bar
        # closes is the same opportunity.
        self._signalled: set[tuple[float, int]] = set()

    # -- threading (the set_formation idiom) -------------------

    def set_formation(self, frame, tf) -> None:
        """The formation clock + its frame for the scan about to
        run (the scan's own frame is the trigger clock's)."""
        if tf:
            self._formation_tf = str(tf)
        self._formation_frame = frame

    # -- detection ---------------------------------------------

    def _level_context(self, prep: _lv.PreparedLevels,
                       level: _lv.SupportLevel,
                       df: pd.DataFrame, m: int, f_idx: int,
                       atr_m15: np.ndarray) -> dict:
        """Structured H4 + M15 context for the level the touch bar
        held — the assessment record's evidence, computed from the
        real frames, never asserted.

        Every count is CAUSAL to the asking H4 bar ``f_idx``: the
        H4 tests, the last test and the validity read count only
        H4 bars closed by ``f_idx`` (the level's own ``tests``
        counts the whole threaded frame, which in a replay runs
        past the touch — the record must not).  Every claim names
        its source bar (H4 / M15 timestamps inline).  A piece
        that cannot be measured is recorded as unmeasured, never
        invented.
        """
        h4 = prep.frame

        def _ts(idx: int) -> str:
            return str(df.index[idx])

        def _hts(idx: int) -> str:
            return str(h4.index[idx])

        atr = float(atr_m15[m]) if m < len(atr_m15) else 0.0
        tol_m15 = TOUCH_TOL_ATR * atr if atr > 0 else 0.0
        low = float(df["low"].iloc[m])
        close = float(df["close"].iloc[m])
        # --- H4: causal tests / last test / validity -----------
        h4_lows = np.asarray(h4["low"], dtype=float)
        h4_closes = np.asarray(h4["close"], dtype=float)
        h4_atr = _lv.atr(h4)
        tol_h4 = _lv.TOUCH_TOL_ATR * float(h4_atr[level.bar_idx]) \
            if level.bar_idx < len(h4_atr) \
            and float(h4_atr[level.bar_idx]) > 0 else 0.0
        tests = 0
        last_test = -1
        broken_at = -1
        for j in range(level.first_seen, f_idx + 1):
            if h4_lows[j] <= level.price + tol_h4 \
                    and h4_closes[j] > level.price:
                tests += 1
                last_test = j
            if broken_at < 0 and h4_closes[j] < level.price:
                broken_at = j
        if tests > 0:
            bars_since = int(f_idx - last_test)
            last_test_ts = _hts(last_test)
            fresh = (f"last tested {bars_since} H4 bar(s) ago "
                     f"({last_test_ts})")
        else:
            bars_since = None
            last_test_ts = None
            fresh = "fresh — never tested since formation"
        if broken_at >= 0:
            valid = False
            validity = ("broken — an H4 close went below the level "
                        f"at {_hts(broken_at)} (H4 bar {broken_at})")
        else:
            valid = True
            validity = ("intact — no H4 close below the level since "
                        f"formation ({_hts(level.first_seen)})")
        # --- M15: the approach into the level ------------------
        swept = low < level.price
        sweep_depth = (level.price - low) if swept else 0.0
        sweep_atr = (sweep_depth / atr) if swept and atr > 0 else 0.0
        prior: list[int] = []
        for k in range(max(0, m - 20), m):
            if float(df["low"].iloc[k]) <= level.price + tol_m15 \
                    and float(df["close"].iloc[k]) > level.price:
                prior.append(int(k))
        if m >= 3:
            descended = all(
                float(df["close"].iloc[k]) > level.price
                for k in range(m - 3, m))
        else:
            descended = False
        approach = ("price descended into the level from above "
                    "(the 3 closes before the touch bar were all "
                    "above it)" if descended else
                    "price was already around the level in the "
                    "bars before the touch bar")
        return {
            "level_price": float(level.price),
            "swing_low_bar_idx": int(level.bar_idx),
            "swing_low_bar_ts": _hts(level.bar_idx),
            "first_seen_idx": int(level.first_seen),
            "first_seen_ts": _hts(level.first_seen),
            "construction": ("confirmed swing low — lowest low, "
                             "3 bars each side"),
            "tests": int(tests),
            "last_test_idx": (int(last_test)
                              if last_test >= 0 else None),
            "last_test_ts": last_test_ts,
            "bars_since_last_test": bars_since,
            "freshness": fresh,
            "valid": bool(valid),
            "validity": validity,
            "touch_bar_idx": int(m),
            "touch_bar_ts": _ts(m),
            "touch_low": float(low),
            "touch_close": float(close),
            "swept_below": bool(swept),
            "sweep_depth": float(sweep_depth),
            "sweep_depth_atr": float(sweep_atr),
            "prior_m15_touches": len(prior),
            "prior_m15_touch_bars": prior,
            "approach": approach,
        }

    def _detect_at(self, prep: _lv.PreparedLevels,
                   df: pd.DataFrame, m: int,
                   f_idx: int,
                   atr_m15: np.ndarray) -> GoldenSignal | None:
        """The M15 hold at bar ``m`` against the H4 levels usable
        by formation bar ``f_idx``.  None when there is no hold."""
        if m < 0 or m >= len(df) or f_idx < 0:
            return None
        low = float(df["low"].iloc[m])
        close = float(df["close"].iloc[m])
        atr = float(atr_m15[m]) if m < len(atr_m15) else 0.0
        if atr <= 0:
            return None
        tol = TOUCH_TOL_ATR * atr
        # The nearest support to the bar's low (either side): a
        # touch is the low reaching the level within tolerance —
        # the level may sit a fraction above the low (the bar
        # dipped just through it) or just below it.
        level = prep.nearest_support(low, f_idx)
        if level is None:
            return None
        # Touch: the bar's low reached the level (within tolerance).
        if low > level.price + tol:
            return None
        # Hold: the bar closed ABOVE the level.  A close below it
        # is a broken level, not a trade.
        if close <= level.price:
            return None
        key = (level.price, f_idx)
        if key in self._signalled:
            return None
        self._signalled.add(key)
        entry = close
        stop = level.price - STOP_BUFFER_ATR * atr
        risk = entry - stop
        if risk <= 0:
            return None
        tp1 = entry + 1.5 * risk
        tp2 = entry + 2.0 * risk
        ts = df.index[m] if hasattr(df.index[m], "isoformat") else m
        sig = GoldenSignal(
            index=m, timestamp=ts, direction=+1,
            score=BASE_SCORE, kind="levels_h4_sup_buy",
            factors=[
                (f"H4 support {level.price:.1f} held "
                 f"(swing low, bar {level.bar_idx}, "
                 f"{level.tests} prior H4 test(s))"),
                (f"M15 bar {m} touched within {tol:.2f} and closed "
                 f"above at {close:.1f}"),
            ],
            entry_zone=(level.price, entry),
            entry_ref=entry,
            invalidation=stop,
            targets=[tp1, tp2],
            atr=atr,
        )
        # Structured H4 + M15 context for the assessment record
        # (owner order 2026-12-11): the level's construction,
        # tests, freshness and validity from the real H4 frame,
        # the M15 approach into the level, and the relationship
        # between the two — every claim computed here from the
        # frames, with its source bar named.
        ctx = self._level_context(prep, level, df, m, f_idx, atr_m15)
        inv_x = (entry - stop) / atr if atr > 0 else 0.0
        ctx["relationship"] = (
            "M15 hold confirms the H4 support — the touch bar "
            f"closed above the level at {close:.2f} after touching "
            f"it" + ("; it swept below the level first, a rejection "
                     "that strengthens the confirmation"
                     if ctx["swept_below"] else
                     "; no sweep below the level, the low held "
                     "above it"))
        ctx["trade"] = (
            f"H4 support with {ctx['tests']} prior H4 hold(s) "
            f"({ctx['freshness']}) + M15 hold at the level; entry "
            f"{entry:.2f}, stop {stop:.2f} ({inv_x:.2f}x ATR), "
            f"TP1 {tp1:.2f} (1.5R), TP2 {tp2:.2f} (2.0R)")
        sig.live_context = {"h4_level": ctx}
        return sig

    def _scan(self, df, start: int, end: int):
        """Yield (m, signal) for trigger bars start..end.
        One causal code path for live_signal and candidates:
        each trigger bar's read sees formation bars closed by
        that trigger bar's close, and trigger bars <= itself."""
        if self._formation_frame is None:
            return
        prep = _lv.PreparedLevels(self._formation_frame)
        atr_m15 = _lv.atr(df, ATR_N)
        for m in range(start, end + 1):
            f_idx = last_formation_bar(
                df, m, self._formation_frame,
                formation_tf=self._formation_tf,
                trigger_tf=TRIGGER_TF)
            if f_idx < 0:
                continue
            sig = self._detect_at(prep, df, m, f_idx, atr_m15)
            if sig is not None:
                yield m, sig

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or t < 0 or t >= len(df):
            return []
        out = [sig for _m, sig in
               self._scan(df, self._processed + 1, t)]
        self._processed = t
        return out

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        """The research path: ctx.df is the TRIGGER frame
        and the formation frame must be threaded via
        set_formation (the family is a two-clock detector;
        unthreaded, it honestly produces nothing)."""
        df = ctx.df
        if df is None or len(df) < 30 \
                or self._formation_frame is None:
            return []
        out: list[Candidate] = []
        for m, sig in self._scan(df, 0, len(df) - 1):
            oc = simulate_signal_v2(df, sig)
            if oc is None and sig.index + 1 >= len(df):
                # The signal fired on the LAST bar: there is no
                # next bar to simulate an outcome on, so the
                # backtest simulator honestly returns None.  But
                # the live route scans exactly this shape (the
                # frame as of the touch's own close) — a just-fired
                # signal is an OPEN trade, not a failed one.  Carry
                # it as an unresolved outcome (r_net 0.0, exit
                # "open"); the route's executor, not the
                # simulator, decides it.
                from ..backtest.harness import Outcome
                oc = Outcome(signal=sig, entry_index=sig.index,
                             exit_index=sig.index, exit_reason="open",
                             r_net=0.0, hold_bars=0)
            if oc is None:
                continue
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=float(sig.score),
                thesis=(f"{self.name} long @ {sig.entry_ref:.1f} "
                        f"(bar {m}): {'; '.join(sig.factors)}"),
                context=dict(sig.live_context
                             if hasattr(sig, "live_context") else {})))
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "signalled": [[p, f] for p, f in
                              sorted(self._signalled)]}

    def import_state(self, state: dict) -> None:
        state = state or {}
        self._processed = int(state.get("processed", -1))
        self._signalled = {(float(p), int(f)) for p, f in
                           state.get("signalled", [])}
