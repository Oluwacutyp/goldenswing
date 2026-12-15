"""Unregistered intelligence, wired to a surface (wiring lane
2026-12-12).

Five measured playbook families live in the repo but are NOT in
the playbook registry — registration is the owner's call on the
measured numbers, never a wiring lane's.  Before this module,
four of the five were unreachable from the live path entirely:
built, measured, shipped, and invisible to the running engine.
That is the disconnect this module closes: every unregistered
family now has a standing live read on /status (evidence only —
nothing here can place, block, or size an order), its measured
verdict attached, and registration stays one PlaybookSpec line
in playbook_registry.py when the owner calls it.

Verdicts are from the lane records named in each entry; numbers
are copied, not recomputed.  Live reads are bounded tails and
fail honest ("nothing read"), never invented.
"""
from __future__ import annotations

import threading

# name -> (measured verdict, lane record, registration shape)
UNREGISTERED_CATALOG = {
    "macd_momentum": (
        ("owner method primary n=316 exp -0.046R PF 0.89, grade "
         "inverted; dashboard already on /status"),
        "gs-macd-engine-verify",
        "register only on owner call against those numbers",
    ),
    "owner_method": (
        ("all-align SMA + break-retest/breaker + confirmation + "
         "M5 structure +0.102R PF 1.19 n=520 both halves +; "
         "fade-H4 rejected on gold"),
        "gs-owner-method-verify",
        "adoptable shape desk-ready; registration owner's call",
    ),
    "sweep_reclaim": (
        ("+0.079R n=407 PF 1.13; A+ +0.105 both halves +, "
         "B -0.23; strict A+-only n=212 +0.085"),
        "gs-tradingview-mining-verify",
        "strict A+-only is the live shape if registered",
    ),
    "sequence_composition": (
        ("conviction-sequenced: breaker +0.170 n=70, two_touch "
         "+0.179 n=62, ob_retest rescued -0.066 solo -> +0.076 "
         "n=88 both halves +; break_retest dies composed"),
        "gs-sequence-verify",
        "breaker / two_touch conviction-seq are candidates",
    ),
    "market_maker": (
        ("displacement entry +0.390R PF 2.01 n=34 both halves + "
         "(draw-on-liquidity bias); retest entry gives it back"),
        "gs-sequence-verify",
        "displacement-entry shape only; retest is the add",
    ),
}

_TAILS = {"M15": 3000, "M5": 9000, "H1": 800, "H4": 300, "D1": 120}


def _tail(frames: dict, tf: str):
    df = frames.get(tf)
    if df is None or len(df) == 0:
        return None
    return df.iloc[-_TAILS[tf]:].reset_index(drop=True)


def _dir_word(d: int) -> str:
    return {1: "long", -1: "short", 0: "flat"}[int(d)]


_CACHE: dict = {}
#: Guards check/compute/publish as one step (conc4c): publishing
#: key-then-lines let a concurrent reader be served the previous
#: lines under the new key, and a cold cache stampeded the ~2s
#: read once per concurrent /status.
_CACHE_LOCK = threading.RLock()


def unregistered_lines(frames: dict) -> list[str]:
    with _CACHE_LOCK:
        return _unregistered_lines(frames)


def _unregistered_lines(frames: dict) -> list[str]:
    """Standing live reads for the unregistered families.

    Evidence only.  Each family degrades to an honest
    "nothing read" line on missing/short frames or read
    failure — a surface must never crash /status and never
    invent a read.
    """
    # Cache on the content of every tail the reads consume:
    # /status is a hub and the read costs ~2s on real frames.
    # The old key (M15 length + last close) served stale lines
    # when H1/H4/D1/M5 moved under an unchanged M15 close, and
    # crashed /status outright on a frame without a close
    # column — the key path sat outside the families' guards
    # (cache-identity lane).
    tails: dict = {}
    key = None
    try:
        tails = {tf: _tail(frames, tf) for tf in _TAILS}
        from ..frame_identity import frames_content_key
        key = frames_content_key(tails)
    except Exception:  # noqa: BLE001 — surface, never crash
        tails = {}
        key = None
    if key is not None and _CACHE.get("key") == key:
        return list(_CACHE["lines"])
    lines: list[str] = []
    m15, h1 = tails.get("M15"), tails.get("H1")

    # Owner-method bias: all-align SMA direction per timeframe.
    try:
        from ..playbooks.owner_method import direction_series
        parts = []
        for tf in ("H4", "H1", "M15"):
            df = tails.get(tf)
            if df is None or len(df) < 200:
                parts.append(f"{tf} ?")
            else:
                parts.append(
                    f"{tf} {_dir_word(direction_series(df)[-1])}")
        lines.append("owner-method bias (SMA 50/200): "
                     + " · ".join(parts)
                     + " — unregistered, +0.102R measured")
    except Exception as exc:  # noqa: BLE001 — surface, never crash
        lines.append(f"owner-method bias: read failed "
                     f"({type(exc).__name__}: {exc})")

    # Sweep-reclaim: latest scored signal on the M15 tail.
    try:
        if m15 is None or len(m15) < 400:
            lines.append("sweep-reclaim: no M15 frame yet — "
                         "nothing read")
        else:
            from ..playbooks.sweep_reclaim import detect
            sigs = detect(m15, h1)
            if not sigs:
                lines.append("sweep-reclaim: no signal on "
                             f"{len(m15)} M15 bars — unregistered")
            else:
                s = sigs[-1]
                age = len(m15) - 1 - s.index
                lines.append(
                    f"sweep-reclaim: last {_dir_word(s.direction)} "
                    f"grade {s.grade} score {s.score:.0f} "
                    f"{age} M15 bars ago — unregistered, "
                    "+0.079R measured")
    except Exception as exc:  # noqa: BLE001 — surface, never crash
        lines.append(f"sweep-reclaim: read failed "
                     f"({type(exc).__name__}: {exc})")

    # Sequence composition + market-maker displacement: recent
    # conviction-sequenced entries on the bounded tail.  These
    # are the registration candidates; the read shows whether
    # the sequence is completing lately, not a trade call.
    try:
        m5, h4, d1 = (tails.get("M5"), tails.get("H4"),
                      tails.get("D1"))
        if m15 is None or m5 is None or h1 is None or h4 is None \
                or len(m15) < 400:
            lines.append("sequence/MM: frames incomplete — "
                         "nothing read")
        else:
            from ..playbooks.market_maker import build_context, gen_pools, gen_triggers
            from ..playbooks.sequence_composition import (
                conviction_sequence_triggers,
                mm2_triggers,
            )
            ctx = build_context(m15, m5, h1, h4)
            trig = gen_triggers(m15)
            recent = len(m15) - 96  # last ~day of M15
            parts = []
            for kind in ("breaker", "two_touch"):
                ts = [t for t in trig if t.kind == kind]
                seq, _funnel, _journal = \
                    conviction_sequence_triggers(m15, ctx, ts)
                n_recent = sum(1 for t in seq
                               if t.index >= recent)
                parts.append(f"{kind}-seq {n_recent} in last 96 "
                             "M15 bars")
            if d1 is not None and len(d1) >= 20:
                pools = gen_pools(m15, d1)
                mm, _f = mm2_triggers(
                    m15, ctx, pools, entry_mode="displacement")
                n_mm = sum(1 for t in mm if t.index >= recent)
                parts.append(f"MM-displacement {n_mm} in last 96")
            lines.append("sequence/MM: " + " · ".join(parts)
                         + " — unregistered, breaker +0.170 / "
                           "MM +0.390R measured")
    except Exception as exc:  # noqa: BLE001 — surface, never crash
        lines.append(f"sequence/MM: read failed "
                     f"({type(exc).__name__}: {exc})")

    if key is not None:
        _CACHE.update(key=key, lines=list(lines))
    return lines
