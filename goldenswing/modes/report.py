"""Phase-5 report: MODES.md + data/modes_results.json.

Runs the three modes independently, then the swing routing study
(OFF → measured matrix → ON), and writes the numbers.  The verdict
prose in MODES.md is hand-written after the run, against these
numbers — the generator only guarantees the numbers are all here.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import tempfile
import unicodedata
from pathlib import Path

from ..backtest.data import REPO_ROOT
from .config import FAST_SCALP, SCALP, SWING
from .routing import PHASE_GROUPS, matrix_rows
from .runner import ModeRun, RoutingStudy, run_mode, run_swing_routing
from ..golden.detector import PLAYBOOKS


_MAX_RENDER = 1e15


def _plain_dict(b) -> dict:
    """Stored entries: a lying dict subclass's get/items must
    not fabricate stats the book never carried (modes6a)."""
    return dict.copy(b) if isinstance(b, dict) else {}


def _plain_float(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        return float.__float__(v) if isinstance(v, float) \
            else float(int.__int__(v))
    except OverflowError:
        return None


def _num(b, key: str, lo=None, hi=None):
    """Bounded finite stat or None — unknown is n/a, never a
    fabricated 0.0 win rate / PF / Sharpe.  Stored value, never
    a lying subclass's __float__ (modes6a)."""
    v = _plain_dict(b).get(key)
    v = _plain_float(v)
    if v is None:
        return None
    if not math.isfinite(v) or abs(v) > _MAX_RENDER:
        return None
    if lo is not None and v < lo:
        return None
    if hi is not None and v > hi:
        return None
    return v


def _fmt(v, fmt="{:.2f}"):
    return "n/a" if v is None else fmt.format(v)


def _count(v):
    f = _plain_float(v)
    if f is None:
        return None
    if not math.isfinite(f) or f < 0 or f > 10 ** 12 \
            or f != int(f):
        return None
    return int(f)


def _n(v) -> str:
    n = _count(v)
    return str(n) if n is not None else "n/a"


_SECRET_KEY_RE = re.compile(
    r"token|secret|password|passwd|api_?key|private_?key|"
    r"credential|authorization", re.IGNORECASE)
_SECRET_TEXT_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|api[_-]?key|"
    r"authorization|bearer)\s*[:=]\s*\S+")


def _canon_key(key: str) -> str:
    text = unicodedata.normalize("NFKC", str.__str__(key))
    text = "".join(ch for ch in text
                   if ch not in "\u200b\u200c\u200d\ufeff\u00ad")
    return " ".join(text.split()).casefold()


def _line(v, cap=200) -> str:
    raw = str.__str__(v) if isinstance(v, str) else str(v)
    raw = _SECRET_TEXT_RE.sub(r"\1=<redacted>", raw)
    text = "".join(
        ch if ch.isprintable() and ch not in "\u2028\u2029"
        else " " for ch in raw)
    return " ".join(text.split())[:cap]


def _md(v) -> str:
    text = (_line(v).replace("\\", "\\\\")
            .replace("|", "\\|").replace("[", "\\[")
            .replace("]", "\\]").replace("`", "'")
            .replace("<", "‹").replace(">", "›")
            .replace("*", "\\*").replace("_", "\\_")
            .replace("~", "\\~"))
    # Spreadsheet-formula label, never a name.
    return "'" + text if text[:1] in ("=", "+", "-", "@") \
        else text


def _book_row(label: str, b: dict, max_trades=None) -> str:
    b = _plain_dict(b)
    trades = _count(b.get("trades"))
    if trades is not None and max_trades is not None \
            and trades > max_trades:
        # More book trades than signals simulated: the row is
        # fabricated, withheld whole (modes6a).
        return (f"| {_md(label)} | n/a | n/a | n/a | n/a | "
                "n/a | n/a | n/a | n/a |")
    if trades == 0:
        # Empty evidence: no win%/PF/return was measured.
        return (f"| {_md(label)} | 0 | n/a | n/a | n/a | "
                "n/a | n/a | n/a | n/a |")
    ret = _num(b, "return_pct")
    ret_negative = ret is not None and ret < 0
    dd = _num(b, "max_dd_pct", 0.0, 100.0)
    win = _num(b, "win_rate", 0.0, 100.0)
    pf = _num(b, "pf", 0.0)
    avg = _num(b, "avg_r")
    if win is not None and ((win == 0 and pf) or win == 100):
        pf = None   # 0% wins cannot profit; 100% PF is not finite
    if win is not None and ((win == 0 and avg is not None
                             and avg > 0)
                            or (win == 100 and avg is not None
                                and avg <= 0)):
        avg = None
    # PF/avg/return signs are one fact in three columns:
    # PF<1 cannot average positive R or return positive, and
    # the mirrors hold.  Contradictory columns read n/a.
    if pf is not None and avg is not None and (
            (pf < 1 and avg > 0.001)
            or (pf > 1 and avg < -0.001)
            or (pf == 1 and abs(avg) > 0.001)
            or (pf == 0 and avg > 0.001)):
        avg = None
        ret = None
    if win is not None and ret is not None and (
            (win == 100 and ret <= 0)
            or (win == 0 and ret > 0)):
        ret = None
    # Cross-column geometry (modes6a): win% of a trade count is
    # a count of wins; PF/avg/return signs agree; a negative
    # return was drawn down through.
    if win is not None and trades:
        wins = win * trades / 100.0
        if abs(wins - round(wins)) > 0.001 * trades + 1e-9:
            win = None
    if pf is not None and ret is not None and (
            (pf > 1 and ret < -0.001) or (pf < 1 and ret > 0.001)
            or (pf == 1 and abs(ret) > 0.001)):
        ret = None
    if avg is not None and ret is not None and (
            (avg > 0.001 and ret < -0.001)
            or (avg < -0.001 and ret > 0.001)):
        ret = None
    if dd == 0 and (ret_negative
                    or (avg is not None and avg < 0)):
        dd = None
    return (f"| {_md(label)} | "
            f"{trades if trades is not None else 'n/a'} | "
            f"{_fmt(win, '{:.1f}')} | "
            f"{_fmt(pf)} | "
            f"{_fmt(ret, '{:+.2f}') + '%' if ret is not None else 'n/a'} | "
            f"{_fmt(dd) + '%' if dd is not None else 'n/a'} | "
            f"{_fmt(_num(b, 'sharpe'))} | "
            f"{_fmt(avg, '{:+.3f}')} | "
            f"{_fmt(_num(b, 'avg_hold', 0.0), '{:.1f}')} |")


def _strict(obj, _seen=None, _depth=0):
    """Strict-JSON seam: non-finite floats become null, never bare
    NaN/Infinity tokens that blank strict parsers.

    Unknown types and unrenderable ints become null (unknown),
    never a default=str repr dressed as a stat; a non-str key or
    a circular structure is refused loudly — {1: "a", "1": "b"}
    used to stringify-collide and silently drop a value, a set
    crashed dumps, and 10**5000 crashed on the int digit limit."""
    # Stored plain values throughout: a lying subclass's
    # __float__/__abs__/__eq__/__hash__/items/__iter__ must not
    # dress a different value as the stat (modes6a).
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, str):
        return str.__str__(obj)
    if isinstance(obj, float):
        plain = float.__float__(obj)
        return plain if math.isfinite(plain) else None
    if isinstance(obj, int):
        plain = int.__int__(obj)
        return plain if abs(plain) <= 10 ** 15 else None
    if isinstance(obj, (dict, list, tuple)):
        if _depth > 100:
            return None   # absurd nesting: unknown, not a crash
        seen = set() if _seen is None else _seen
        if id(obj) in seen:
            raise ValueError("circular structure is not strict JSON")
        seen.add(id(obj))
        try:
            if isinstance(obj, dict):
                out = {}
                for k, v in dict.copy(obj).items():
                    if not isinstance(k, str):
                        raise ValueError(  # noqa: TRY004 - refusal
                            f"non-str JSON key {k!r} would collide "
                            f"or fabricate on stringification")
                    key = str.__str__(k)
                    if key in out or any(
                            _canon_key(existing) == _canon_key(key)
                            for existing in out):
                        raise ValueError(
                            f"duplicate JSON key {key!r} would "
                            f"silently drop a value")
                    # Secret-named values are unknown in an
                    # exported results file, never carried.
                    out[key] = None if _SECRET_KEY_RE.search(
                        _canon_key(key)) else _strict(
                            v, seen, _depth + 1)
                return out
            items = list.copy(obj) if isinstance(obj, list) \
                else tuple.__getitem__(obj, slice(None))
            return [_strict(v, seen, _depth + 1) for v in items]
        finally:
            seen.discard(id(obj))
    return None


def _shadow_num(b, key, lo=None, hi=None):
    """Shadow stat, n/a on an empty shadow book: n=0 measured
    no win rate, however the dict is dressed."""
    if _count(_plain_dict(b).get("n")) == 0:
        return None
    return _num(b, key, lo, hi)


def _mode_section(r: ModeRun) -> list[str]:
    m = r.mode
    bars = _count(getattr(r, "bars", None))
    years = _num({"y": getattr(r, "years", None)}, "y", 0.0)
    peers = _plain_dict(getattr(r, "peers_available", None))
    kinds = getattr(m, "allowed_kinds", None)
    if kinds is None:
        kinds_txt = "all"
    elif isinstance(kinds, str):
        kinds_txt = _line(kinds, 64) or "unknown"
    elif isinstance(kinds, (set, frozenset, list, tuple)):
        # An empty kind set blocks EVERY kind — it rendered "all",
        # the exact opposite of the filter that ran.
        if isinstance(kinds, list):
            kinds = list.copy(kinds)
        elif isinstance(kinds, tuple):
            kinds = tuple.__getitem__(kinds, slice(None))
        elif isinstance(kinds, frozenset):
            kinds = frozenset.copy(kinds)
        else:
            kinds = set.copy(kinds)
        kinds_txt = (", ".join(sorted(_line(k, 64) for k in kinds
                                      if isinstance(k, str)))
                     or "none (every kind blocked)")
    else:
        kinds_txt = "unknown"
    cost = _num({"c": getattr(m, "cost_per_oz", None)}, "c", 0.0)
    horizon = _count(getattr(m, "horizon", None))
    disp = _num({"d": getattr(m, "min_displacement", None)}, "d", 0.0)
    n_scan = _count(getattr(r, "n_scanned", None))
    n_filt = _count(getattr(r, "n_filtered", None))
    n_sim = _count(getattr(r, "n_simulated", None))
    skipped = (n_filt - n_sim if n_filt is not None
               and n_sim is not None and n_filt >= n_sim else None)
    signals_bad = (
        (n_scan is not None and n_filt is not None
         and n_filt > n_scan)
        or (n_scan is not None and n_sim is not None
            and n_sim > n_scan)
        or (n_filt is not None and n_sim is not None
            and n_sim > n_filt))
    def _n(v):
        return str(v) if v is not None else "n/a"
    # Cross-count honesty (modes6a): shadow is a subset of the
    # simulated outcomes, shadow60 a subset of shadow.  Counts
    # are _count-ed, never rendered raw.
    shadow = _plain_dict(getattr(r, "shadow", None))
    shadow60 = _plain_dict(getattr(r, "shadow60", None))
    shadow_n = _count(shadow.get("n"))
    shadow60_n = _count(shadow60.get("n"))
    if shadow_n is not None and n_sim is not None \
            and shadow_n > n_sim:
        shadow, shadow_n = {}, None
    if shadow60_n is not None and (
            (shadow_n is not None and shadow60_n > shadow_n)
            or (n_sim is not None and shadow60_n > n_sim)):
        shadow60, shadow60_n = {}, None
    lines = [
        f"## Mode: {_line(getattr(m, 'name', '?'), 64)} "
        f"({_line(getattr(m, 'interval', '?'), 32)})",
        "",
        f"**Data:** GC=F {_line(getattr(m, 'interval', '?'), 32)}, "
        f"{f'{bars:,}' if bars is not None else 'n/a'} bars, "
        f"{_line(getattr(r, 'start', '?'), 32)} → "
        f"{_line(getattr(r, 'end', '?'), 32)} "
        f"({_fmt(years, '{:.3f}')} years). RS peers at the same "
        f"interval: " + (", ".join(
            f"{_line(k, 64)} "
            f"{'available' if v is True else 'UNAVAILABLE'}"
            for k, v in sorted(peers.items(), key=lambda kv: str(kv[0])))
            or "none recorded") + ".",
        "",
        f"Filters: killzone_only="
        f"{m.killzone_only if isinstance(getattr(m, 'killzone_only', None), bool) else 'unknown'}, "
        f"allowed_kinds={kinds_txt}, "
        f"min_displacement={_fmt(disp)}, "
        f"exit={_line(getattr(m, 'exit_style', '?'), 64)}, "
        f"horizon={_n(horizon)} bars, "
        f"cost=${_fmt(cost)}/oz.",
        "",
        ("Signals: counts inconsistent (filtered/simulated "
         "exceed scanned) — withheld, never rendered as "
         "measured." if signals_bad else
         f"Signals: {_n(n_scan)} scanned → {_n(n_filt)} after mode "
         f"filters → {_n(n_sim)} simulated "
         f"({_n(skipped)} skipped by the simulator)."),
        "",
        "| Book @ ≥60 | Trades | Win% | PF | Return | MaxDD | Sharpe | "
        "Avg R | Avg hold (bars) |",
        "|---|---|---|---|---|---|---|---|---|",
        _book_row("real cost ($0.45/oz)", r.book, max_trades=n_sim),
        _book_row("zero cost (signal quality only)",
                  r.book_zero_cost, max_trades=n_sim),
        "",
        f"Shadow (all simulated signals, standalone): n="
        f"{_n(shadow_n)}, "
        f"win {_fmt(_shadow_num(shadow, 'win_rate', 0.0, 100.0), '{:.1f}')}%, "
        f"avg R {_fmt(_shadow_num(shadow, 'avg_r'), '{:+.3f}')}, "
        f"PF {_fmt(_shadow_num(shadow, 'pf', 0.0))}. "
        f"Shadow @≥60: "
        f"n={_n(shadow60_n)}, "
        f"avg R {_fmt(_shadow_num(shadow60, 'avg_r'), '{:+.3f}')}.",
    ]
    cost_mean = _num({"v": getattr(r, "cost_r_mean", None)}, "v", 0.0)
    if cost_mean is not None:
        _median = _num({"v": r.cost_r_median}, "v", 0.0)
        _p90 = _num({"v": r.cost_r_p90}, "v", 0.0)
        if _median is not None and _p90 is not None \
                and _median > _p90:
            _median = _p90 = None   # impossible quantiles
        lines += [
            "",
            f"**Cost in R** (per simulated trade, cost / risk at the "
            f"buffered stop): mean {cost_mean:.3f}R, median "
            f"{_fmt(_median, '{:.3f}')}R, "
            f"p90 {_fmt(_p90, '{:.3f}')}R. "
            f"For scale, the same $0.45 costs 0.022R on the swing "
            f"mode's H1 stops (VALIDATION.md).",
        ]
        mix = _plain_dict(getattr(r, "exit_mix", None))
        parts, shares = [], []
        for k in sorted(mix, key=str):
            v = _num({"v": mix[k]}, "v", 0.0, 100.0)
            shares.append(v)
            parts.append(f"{_line(k, 64)} {_fmt(v, '{:.1f}')}%")
        if parts and all(v is not None for v in shares) \
                and abs(sum(shares) - 100.0) > 1.0:
            lines.append(
                "Book exit mix: unknown (shares do not "
                "sum to 100%).")
        elif parts:
            lines.append("Book exit mix: " + ", ".join(parts) + ".")
    lines.append("")
    return lines


def _cap_render(table):
    """Cap strictly below the golden threshold, else n/a: a cap
    of 99 against a 60 gate mutes nothing while the prose
    claims a cap (modes6a)."""
    cap = _num({"v": getattr(table, "cap", None)}, "v", 0.0)
    thr = _num({"v": getattr(table, "golden_threshold", None)},
               "v", 0.0)
    thr = thr if thr is not None and thr > 0 else 60.0
    return cap if cap is not None and 0 < cap < thr else None


def _routing_section(st: RoutingStudy) -> list[str]:
    lines = [
        "## Phase→playbook routing (swing mode)",
        "",
        f"Matrix measured from the routing-OFF shadow book "
        f"({_n(getattr(st, 'n_signals_off', None))} simulated "
        f"signals, GC=F H1, "
        f"{_line(getattr(st, 'start', '?'), 32)} → "
        f"{_line(getattr(st, 'end', '?'), 32)}). Playbooks: "
        f"**sweep_reversal** "
        f"(detector kind), **breakout** (continuation riding a fresh "
        f"BOS, age ≤ 5), **trend_continuation** (any other "
        f"continuation). Muting rule: avg R < 0 AND n ≥ "
        f"{_n(getattr(st.table, 'min_n', None)) if st.table else 30} "
        f"→ the playbook is capped at "
        f"{_fmt(_cap_render(st.table), '{:g}') if st.table else '59'} "
        f"in that phase.",
        "",
        "| Phase | " + " | ".join(
            f"{pb} n / win% / avg R" for pb in PLAYBOOKS) + " |",
        "|---|" + "---|" * len(PLAYBOOKS),
    ]
    cells = _plain_dict(getattr(st, "cells", None))
    muted_raw = getattr(st.table, "muted", None) if st.table else None
    if isinstance(muted_raw, (set, frozenset)):
        muted_raw = set.copy(muted_raw) \
            if isinstance(muted_raw, set) \
            else frozenset.copy(muted_raw)
    elif isinstance(muted_raw, list):
        muted_raw = list.copy(muted_raw)
    elif isinstance(muted_raw, tuple):
        muted_raw = tuple.__getitem__(muted_raw, slice(None))
    else:
        muted_raw = ()
    muted_set = frozenset(
        (str.__str__(k[0]), str.__str__(k[1])) for k in muted_raw
        if isinstance(k, (tuple, list)) and len(k) == 2
        and isinstance(k[0], str) and isinstance(k[1], str))
    min_n = _count(getattr(st.table, "min_n", None)) \
        if st.table else 30
    # Cell counts sum to at most the OFF shadow book; more is
    # fabricated sample (modes6a).
    cell_total = sum(
        n for n in (_count(getattr(c, "n", None))
                    for c in cells.values()) if n is not None)
    n_off = _count(getattr(st, "n_signals_off", None))
    cells_bad = n_off is not None and cell_total > n_off
    for ph in PHASE_GROUPS:
        row = [f"| {_md(ph)}"]
        for pb in PLAYBOOKS:
            c = cells.get((ph, pb)) if not cells_bad else None
            n = _count(getattr(c, "n", None)) if c is not None else None
            if c is None:
                row.append("— (n unknown)")
            elif n == 0:
                row.append("— (n=0)")
            elif n is None:
                row.append("— (n unknown)")
            else:
                avg_r = _num({"v": getattr(c, "avg_r", None)}, "v")
                # MUTED only where the measured rule holds: a
                # winning or under-sampled cell labelled MUTED
                # fabricates a routing decision (modes6a).
                muted = (ph, pb) in muted_set \
                    and not (avg_r is not None and avg_r >= 0) \
                    and not (min_n is not None and n < min_n)
                row.append(
                    f"{n} / "
                    f"{_fmt(_num({'v': getattr(c, 'win_rate', None)}, 'v', 0.0, 100.0), '{:.1f}')} / "
                    f"{_fmt(avg_r, '{:+.3f}')}"
                    + (" **MUTED**" if muted else ""))
        lines.append(" | ".join(row) + " |")
    lines += [
        "",
        f"Signals emitted: OFF "
        f"{_n(getattr(st, 'n_signals_off', None))} simulated, ON "
        f"{_n(getattr(st, 'n_signals_on', None))} simulated "
        f"(routing caps scores; it does not change the emitted set).",
        "",
        "| Book | Trades | Win% | PF | Return | MaxDD | Sharpe | "
        "Avg R | Avg hold |",
        "|---|---|---|---|---|---|---|---|---|",
        _book_row("Routing OFF @ ≥60", st.off_book60,
                  max_trades=_count(getattr(st, "n_signals_off",
                                            None))),
        _book_row("Routing ON @ ≥60", st.on_book60,
                  max_trades=_count(getattr(st, "n_signals_on",
                                            None))),
        _book_row("Routing OFF @ ≥50", st.off_book50,
                  max_trades=_count(getattr(st, "n_signals_off",
                                            None))),
        _book_row("Routing ON @ ≥50", st.on_book50,
                  max_trades=_count(getattr(st, "n_signals_on",
                                            None))),
        "",
        f"Shadow @≥60 avg R: OFF "
        f"{_fmt(_num(st.off_shadow60, 'avg_r'), '{:+.3f}')} "
        f"(n={_n(_plain_dict(st.off_shadow60).get('n'))}) → ON "
        f"{_fmt(_num(st.on_shadow60, 'avg_r'), '{:+.3f}')} "
        f"(n={_n(_plain_dict(st.on_shadow60).get('n'))}) "
        f"— the ON shadow grade mechanically excludes the muted "
        f"cells from the ≥60 region, so it is not independent "
        f"evidence; the book comparison is the test.",
        "",
    ]
    return lines


def build_modes_report(swing: ModeRun, scalp: ModeRun, fast: ModeRun,
                       routing: RoutingStudy) -> str:
    lines = [
        "# GoldenSwing — Modes + Phase Routing (Phase 5)",
        "",
        "**Method:** one market read (MarketReader + FeatureEngine), "
        "one detector (Phase-2 flags + Combo A {relstr, volume, "
        "phases}), three execution modes differing only in timeframe, "
        "entry filters, exit style and horizon.  Costs are NOT "
        "rescaled per mode: $0.45/oz round trip everywhere, so the "
        "cost-as-R at scalp timeframes is measured, not assumed.  "
        "Every mode run is independent (own data, own reader pass, "
        "own detector).",
        "",
        "**Reproduction anchors:** swing book @ ≥60 must equal "
        "VALIDATION.md combo A (+25.62% / PF 1.22 / 199 trades); the "
        "routing-OFF book is the same run by construction and must "
        "match it too.",
        "",
    ]
    lines += _mode_section(swing)
    lines += _routing_section(routing)
    lines += _mode_section(scalp)
    lines += _mode_section(fast)
    lines += [
        "## Verdicts",
        "",
        "VERDICTS_PLACEHOLDER",
        "",
        "## Caveats",
        "",
        "- The routing matrix is computed from the SAME window it "
        "routes on: the ON/OFF comparison tests the routing "
        "mechanism in-sample, it is not out-of-sample proof.  A "
        "walk-forward split (derive the table on window A, route on "
        "window B) is the honest next test and has NOT been run.",
        "- Scalp samples are ~60 days (yfinance intraday cap) against "
        "the swing mode's 2 years, inside the same bullish gold "
        "regime.  Scalp verdicts are weaker claims and are labelled "
        "as such.",
        "- Bar-count parameters of the shared reader/features rescale "
        "with the timeframe (48-bar AMD base = 48h on H1, 12h on "
        "M15, 4h on M5).  That is what 'same read, faster clock' "
        "means here; per-timeframe reparametrisation was NOT done "
        "and would be a different experiment.",
        "- The MTF feature family's HTF mapping assumes hourly bars "
        "(it keys HTF states to bar start + 1h).  MTF is computed but "
        "NOT scored in any mode (not in Combo A); on sub-hourly "
        "frames its values can be up to one bar early and must not "
        "be enabled there before that mapping is fixed.",
        "- GC=F 5m/15m volume is real futures volume; yfinance "
        "intraday bars can contain partial/odd-lot prints the live "
        "feed would differ on.  No slippage beyond the flat cost.",
        "",
    ]
    return "\n".join(lines)


def _write_atomic(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically, never through a symlink.

    The predictable ``<name>.tmp`` temp was a write-through: a planted
    symlink there redirected the report into its target.  Unique
    O_EXCL temp (mkstemp) in the parent, refuse a symlinked parent
    or result, re-check both before the replace."""
    if not isinstance(text, str):
        raise TypeError(f"report text must be str, got {type(text)}")
    path = Path(path)
    parent = path.parent
    if path.is_dir():
        raise ValueError(f"refusing to replace a directory: {path}")
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(p.is_symlink() for p in absolute.parents) \
            or path.is_symlink() \
            or (path.exists() and not path.is_file()):
        raise ValueError(f"refusing to write through symlink: {path}")
    parent.mkdir(parents=True, exist_ok=True)
    if any(p.is_symlink() for p in absolute.parents) \
            or path.is_symlink() \
            or (path.exists() and not path.is_file()):
        raise ValueError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=path.name + ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if any(p.is_symlink() for p in absolute.parents) \
                or path.is_symlink():
            raise ValueError(
                f"refusing to write through symlink: {path}")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _run_to_json(r: ModeRun) -> dict:
    return {
        "mode": str.__str__(r.mode.name)
        if isinstance(r.mode.name, str) else None,
        "interval": str.__str__(r.mode.interval)
        if isinstance(r.mode.interval, str) else None,
        "bars": r.bars, "start": r.start, "end": r.end,
        "years": r.years, "peers_available": r.peers_available,
        "n_scanned": r.n_scanned, "n_filtered": r.n_filtered,
        "n_simulated": r.n_simulated, "book": r.book,
        "book_zero_cost": r.book_zero_cost, "shadow": r.shadow,
        "shadow60": r.shadow60, "cost_r_mean": r.cost_r_mean,
        "cost_r_median": r.cost_r_median, "cost_r_p90": r.cost_r_p90,
        "exit_mix": r.exit_mix,
    }


def main5(argv: list[str] | None = None) -> None:
    # allow_abbrev=False: `--refresh` must not dispatch the
    # data-refresh run the operator did not type in full.
    ap = argparse.ArgumentParser(
        description="GoldenSwing Phase-5 modes",
        allow_abbrev=False)
    ap.add_argument("--refresh-data", action="store_true")
    args = ap.parse_args(argv)

    swing = run_mode(SWING, refresh=args.refresh_data)
    routing = run_swing_routing(refresh=args.refresh_data)
    scalp = run_mode(SCALP, refresh=args.refresh_data)
    fast = run_mode(FAST_SCALP, refresh=args.refresh_data)

    payload = {
        "swing": _run_to_json(swing),
        "scalp": _run_to_json(scalp),
        "fast_scalp": _run_to_json(fast),
        "routing": {
            "cells": {f"{ph}|{pb}": {"n": c.n, "win_rate": c.win_rate,
                                     "avg_r": c.avg_r, "total_r": c.total_r}
                      for (ph, pb), c in _plain_dict(
                          routing.cells).items()
                      if isinstance(ph, str)
                      and isinstance(pb, str)},
            "muted": sorted(f"{ph}|{pb}"
                            for ph, pb in (routing.table.muted
                                           if routing.table else [])),
            "off_book60": routing.off_book60,
            "on_book60": routing.on_book60,
            "off_book50": routing.off_book50,
            "on_book50": routing.on_book50,
            "off_shadow60": routing.off_shadow60,
            "on_shadow60": routing.on_shadow60,
        },
    }
    # Build and serialize EVERYTHING before writing anything: the
    # results JSON used to land first, so a report-build failure
    # left fresh numbers beside a stale MODES.md, reading as a
    # completed run.  No default=str — a junk stat is null via
    # _strict, never a repr dressed as a number.
    report = build_modes_report(swing, scalp, fast, routing)
    results_text = json.dumps(_strict(payload), indent=2,
                              allow_nan=False)
    results = REPO_ROOT / "data" / "modes_results.json"
    _write_atomic(results, results_text)
    out = REPO_ROOT / "MODES.md"
    _write_atomic(out, report)
    print(report)
    print(f"\n[written to {out}]")


if __name__ == "__main__":
    main5()
