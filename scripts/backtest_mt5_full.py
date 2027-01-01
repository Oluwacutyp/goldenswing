"""Full-engine backtest on NATIVE per-timeframe MT5 data. NO RESAMPLING.

Runs the REAL engine — ``MT5Runner`` (same class EC2 runs) over
historical bars through the simulated broker/feed from
``backtest_full_engine`` — with one difference that is the whole
point of this script: every timeframe's bars come from that
timeframe's own MT5 bars (see ``goldenswing/backtest/mt5_native_data``).
No ``_resample`` call exists on this path.

AUTO-FETCH (2026-10-16, owner rule): this script runs on the
machine WITH MT5, so on start it fetches the data itself from the
running terminal (``goldenswing/backtest/mt5_fetch.py``):
``copy_rates_range`` for every TF + ``copy_ticks_range`` (one tick
stream) for the requested window, cached to ``data/mt5_native/``
so a second run is instant. No manual CSV export. If MT5 is not
running / not logged in, it FAILS with a clear message — it never
falls back to OANDA CSVs, never resamples, never silently uses
the M1 proxy. ``--no-fetch`` runs on the cache only (fails if the
cache does not cover the window).

M1/M5/M15/M30 fallback: when the terminal has no cached bars
for a sub-hourly TF but HAS ticks, that TF's bars are
aggregated from the tick stream itself (Bid OHLC per minute
bucket) and flagged ``built_from_ticks`` in the provenance —
never resampled from H1. The same tick-aggregation fallback
applies to HTF bars (H1/H4/D1/W1/MN1): ticks are the source
truth and contain the session boundaries, so a TF with no
native bars is built from ticks (flagged) instead of blocking.
No ticks at all still BLOCKS — with diagnostics.

Ticks: real MT5 ``copy_ticks_range`` from the terminal. Without
real ticks the run refuses unless ``--allow-m1-proxy`` smoke-runs
on the labelled M1 approximation (4 invented ticks per M1 bar) —
flagged ``ticks: m1_proxy`` in the report, never presented as a
tick backtest.

OWNER ADDENDUM (2026-10-16) — NO SHORTCUT. Overrides any time
shortcut:

- The backtest runs for AS LONG AS IT NEEDS TO. No --max-bars
  cap, no time limit, no early exit, no sampling. Full window,
  full engine, full ticks. ``runner.run(max_ticks=len(ticks))``
  runs EVERY tick. There is deliberately no --days / --max-bars /
  --only-playbook flag on this path.
- EXPORT RESULTS TO TELEGRAM on completion: the summary goes to
  Telegram via the vault-backed tg-call on every real-tick full
  run (report + JSON are also written to ``data/``). If the
  Telegram send fails, the failure is reported loudly (stderr +
  ``results.json: telegram``) — never silently skipped.
- BACKTEST TESTS WHAT IS LIVE / GOING LIVE: exactly the code on
  the main branch as-is — the live engine, ALL playbooks, ALL
  gates. No playbook picking, no disabling mean reversion, no
  cherry-picking, no threshold tuning to make numbers look good.
  If mean reversion loses, the report says it loses. Honest
  numbers only.

Usage:
  cd ~/workspace/goldenswing && .venv/bin/python \
      scripts/backtest_mt5_full.py --coverage      # fetch + report
  cd ~/workspace/goldenswing && .venv/bin/python \
      scripts/backtest_mt5_full.py --out DIR [--allow-m1-proxy]
  # one command: fetches the last 3y from MT5, then runs:
  cd ~/workspace/goldenswing && .venv/bin/python \
      scripts/backtest_mt5_full.py --out data/mt5_bt_out

Paper only. No live trading. News pause off (no historical
calendar), confirmation auto-fire (timeout default fire) — same
documented simulation choices as backtest_full_engine.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import backtest_full_engine as bfe  # noqa: E402

from goldenswing.backtest.mt5_fetch import (  # noqa: E402
    DEFAULT_CACHE_DIR,
    DEFAULT_SYMBOL,
    MT5Unavailable,
    _cache_covers,
    _cache_covers_tick_window,
    default_window,
    ensure_mt5_native,
)
from goldenswing.backtest.mt5_native_data import (  # noqa: E402
    MissingNativeData,
    coverage_report,
    load_native_frames,
    load_native_ticks,
    ticks_from_m1,
)
from goldenswing.execution.executor import AccountState  # noqa: E402,F401
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.learning import TradeJournal  # noqa: E402
from goldenswing.live.news import NewsCalendar  # noqa: E402



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

class _BasisJournal(TradeJournal):
    """Engine journal stamping close records (the R rows)
    with the registered basis at append, before the hash
    chain seals them. Opens/notes/signals are non-trade
    records and stay unstamped. Live run_mt5 journals
    never get this class: replay provenance only."""

    def append(self, record):
        if type(record) is not dict:
            # A dict subclass would bypass the stamp
            # while TradeJournal accepts it: refuse.
            raise TypeError(
                "journal record is not a plain dict: "
                "refusing an unstamppable record")
        text = record.get("text")
        if record.get("type") == "close" or (
                record.get("type") == "note"
                and type(text) is str and (
                    " partial close " in text
                    and "(banked " in text
                    or text.startswith("mt5 close: ticket ")
                    and text.rstrip().endswith("R)"))):
            # Partial-close notes bank R that never
            # appears in a close record; mt5 close
            # notes carry (+xR): both are R rows.
            record = _reg_basis.stamp_registry_row(
                "backtest_mt5_full.py", record)
        return super().append(record)



def _resolve_window(args) -> tuple[pd.Timestamp, pd.Timestamp]:
    """The fetch window, validated.  Reversed/empty/future windows
    and junk years used to sail through to the fetch (or, with
    --no-fetch, straight into a run labelled with that window)."""
    if getattr(args, "no_fetch", False) \
            and getattr(args, "force_fetch", False):
        print("--no-fetch and --force-fetch conflict", file=sys.stderr)
        raise SystemExit(2)
    years = getattr(args, "years", None)
    if getattr(args, "start", None) and getattr(args, "end", None):
        if years is not None:
            print("--years conflicts with --start/--end",
                  file=sys.stderr)
            raise SystemExit(2)
        try:
            start = pd.Timestamp(args.start, tz="UTC")
            end = pd.Timestamp(args.end, tz="UTC")
        except (ValueError, TypeError) as exc:
            print(f"--start/--end unparseable: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
    elif getattr(args, "start", None) or getattr(args, "end", None):
        print("--start and --end must be given together", file=sys.stderr)
        raise SystemExit(2)
    else:
        try:
            start, end = default_window(
                years=3 if years is None else years)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(2) from exc
    if pd.isna(start) or pd.isna(end) or start >= end:
        print(f"fetch window {start}..{end} is empty/reversed",
              file=sys.stderr)
        raise SystemExit(2)
    now = pd.Timestamp.now(tz="UTC")
    if start >= now or end > now + pd.Timedelta(days=1):
        print(f"fetch window {start}..{end} is in the future",
              file=sys.stderr)
        raise SystemExit(2)
    return start, end


def _cache_covers_window(cache: Path, symbol: str,
                         start: pd.Timestamp,
                         end: pd.Timestamp) -> bool:
    """Cache-only honesty: the cache must cover the requested
    window, or the broker-limited tick window overlapping it the
    way ensure_mt5_native accepts (ticks current to the requested
    end, >= 30 days of overlap).  Anything else is not coverage."""
    if _cache_covers(cache, symbol, start, end):
        return True
    tick_win = _cache_covers_tick_window(cache, symbol)
    if tick_win is None:
        return False
    tick_start, tick_end = tick_win
    overlap = (min(tick_end, end)
               - max(tick_start, start)).total_seconds() / 86400.0
    return tick_end >= end - pd.Timedelta(days=1) and overlap >= 30


def _ensure_data(args) -> tuple[pd.Timestamp, pd.Timestamp, dict]:
    """Auto-fetch from the running MT5 terminal (or cache-only).

    Returns (start, end, manifest). On MT5-unavailable prints the
    clear message and raises SystemExit(3) — never falls back.
    --no-fetch verifies cache coverage of the window (rc3 when the
    cache does not cover it) instead of trusting it blindly.
    """
    start, end = _resolve_window(args)
    cache = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    if args.no_fetch:
        if not _cache_covers_window(
                cache, args.symbol, start, end):
            print(f"BLOCKED — cache {cache} does not cover "
                  f"{start}..{end} for {args.symbol} (--no-fetch): "
                  f"fetch first or widen the cache",
                  file=sys.stderr)
            raise SystemExit(3)
        print(f"cache-only (--no-fetch): {cache}")
        return start, end, {"source": "mt5_cache_only",
                            "cache_dir": str(cache)}
    try:
        manifest = ensure_mt5_native(args.symbol, start, end, cache,
                                     force=args.force_fetch,
                                     terminal_path=args.terminal_path)
    except MT5Unavailable as exc:
        print(f"BLOCKED — {exc}", file=sys.stderr)
        raise SystemExit(3)
    print(f"data: {manifest['source']} ({cache}) "
          f"{start.date()}..{end.date()}")
    return start, end, manifest


def _print_coverage(args) -> int:
    # Coverage prints the diagnosis even when the cache does not
    # cover the window; the rc still says so (3) at the end.
    cache = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    uncovered = False
    try:
        _start, _end, _manifest = _ensure_data(args)
    except SystemExit as exc:
        if exc.code != 3 or not getattr(args, "no_fetch", False):
            raise
        uncovered = True
        _start, _end = _resolve_window(args)
        print(f"cache does NOT cover {_start}..{_end} "
              f"for {args.symbol}")
    cov = coverage_report(cache, args.symbol)
    print("Native per-TF coverage (NO resampling — missing = missing):")
    for tf, c in cov.items():
        if c.missing:
            print(f"  {tf:4} MISSING — no native file")
        else:
            segs = "; ".join(f"{s}..{e} ({n})"
                             for s, e, n in c.segments)
            print(f"  {tf:4} {c.rows:>6} rows  {c.start} -> {c.end}  "
                  f"maxgap {c.gap_days:.0f}d  [{c.source}]")
            print(f"       segments: {segs}")
    try:
        frames, prov = load_native_frames(cache, args.symbol)
        w = prov["window"]
        print(f"\nRun window (tick window): {w['start']} -> {w['end']}")
        if prov.get("built_from_ticks"):
            print(f"Built from MT5 ticks (terminal had no cached "
                  f"bars): {', '.join(prov['built_from_ticks'])}")
    except MissingNativeData as exc:
        print(f"\nBLOCKED: {exc.missing}")
        return 3
    try:
        ticks = load_native_ticks(cache, args.symbol)
    except MissingNativeData:
        print("Ticks: MISSING — real tick backtest needs "
              f"MT5_{args.symbol}_ticks.csv (copy_ticks_range)")
        return 3
    print(f"Ticks: {len(ticks):,} real MT5 ticks")
    if not len(ticks):
        print("Ticks: EMPTY — no real ticks to backtest on")
        return 3
    return 3 if uncovered else 0


DEFAULT_TELEGRAM_CHAT_ID = "5478650254"


def _symbol_refusal(symbol) -> str | None:
    """Broker symbol becomes cache filenames downstream: junk
    (empty/path separators/newlines) is refused, never
    sanitised into a different symbol's data."""
    if not isinstance(symbol, str) or not symbol \
            or symbol[0] in "._-" \
            or any(not (c.isascii() and (c.isalnum()
                        or c in "._-")) for c in symbol):
        return f"--symbol {symbol!r} is not a broker symbol"
    return None


def _chat_refusal(chat) -> str | None:
    if chat is None:
        return None
    digits = chat[1:] if isinstance(chat, str) \
        and chat.startswith("-") else chat
    if not isinstance(chat, str) or not digits \
            or not digits.isascii() or not digits.isdigit() \
            or (len(digits) > 1 and digits.startswith("0")):
        return f"--telegram-chat {chat!r} is not a chat id"
    return None


def build_telegram_summary(report: dict) -> str:
    """One Telegram message: window, TFs, ticks, trades, WR, PF,
    expectancy, max DD, TP1/2/3 hit rates, regime breakdown,
    resampling NONE, full-engine. Honest numbers only — this is
    the live code as-is, nothing disabled or tuned."""
    t = report["trades"]
    w = report["window"]
    # NaN/inf/out-of-range stats printed as measured numbers
    # in the owner's Telegram are fabricated readings: render
    # them "n/a" (unmeasured), never nan/inf/150%.
    def _num(key, fmt, lo=None, hi=None):
        v = t.get(key)
        if type(v) not in (int, float) \
                or not math.isfinite(v) \
                or (lo is not None and v < lo) \
                or (hi is not None and v > hi):
            return "n/a"
        return format(v, fmt)

    def _count(key):
        v = t.get(key)
        return str(v) if type(v) is int and v >= 0 else "n/a"

    prov = report.get("data_provenance", {})
    tfs = ", ".join(
        f"{tf}:{m['rows']}" for tf, m in prov.items()
        if isinstance(m, dict) and "rows" in m)
    tp = report.get("tp_hit_rates", {})
    def _tp(k, v):
        if not isinstance(v, dict):
            return f"{str(k).upper()} n/a"
        hits, den, rate = (v.get("hits"), v.get("denominator"),
                           v.get("rate"))
        if type(hits) is not int or type(den) is not int \
                or not 0 <= hits <= den or den <= 0 \
                or type(rate) not in (int, float) \
                or not math.isfinite(rate) or not 0 <= rate <= 1 \
                or abs(rate - hits / den) > 0.01:
            # A rate inconsistent with its own hits/denominator
            # rendered 0/10 as 100% (scripts9a).
            return f"{str(k).upper()} n/a"
        return f"{str(k).upper()} {hits}/{den} ({hits / den:.1%})"
    tp_line = " | ".join(_tp(k, v) for k, v in tp.items()) \
        if isinstance(tp, dict) else "n/a"
    tp_line = tp_line or "n/a"
    reg = report.get("regime_breakdown", {})
    def _reg(r, d):
        name = " ".join(str(r).splitlines())[:40]
        if not isinstance(d, dict):
            return f"{name}: n/a"
        trades, total, wr = (d.get("trades"), d.get("total_r"),
                             d.get("win_rate"))
        if type(trades) is not int or trades < 0 \
                or type(total) not in (int, float) \
                or not math.isfinite(total) or abs(total) > 1e12 \
                or type(wr) not in (int, float) \
                or not math.isfinite(wr) or not 0 <= wr <= 1:
            return f"{name}: n/a"
        return f"{name}: {trades} trades, {total:+.2f}R, WR {wr:.1%}"
    reg_line = "\n".join(_reg(r, d) for r, d in sorted(
        reg.items(), key=lambda kv: str(kv[0]))) \
        if isinstance(reg, dict) else "n/a"
    reg_line = reg_line or "n/a"
    return (
        "📊 GoldenSwing FULL-ENGINE BACKTEST — complete\n"
        + _reg_basis.basis_line("backtest_mt5_full.py")
        + "\n"
        "Full engine, full window, full ticks. Live code as-is: "
        "all playbooks, all gates, nothing disabled, nothing tuned.\n"
        f"Window: {w['start']} -> {w['end_open']}\n"
        f"TFs (native rows): {tfs}\n"
        f"Ticks: {w['ticks']:,} ({prov.get('ticks', '?')})\n"
        f"Trades closed: {_count('closed')} (open at end: "
        f"{_count('open_at_end')})\n"
        f"Win rate: {_num('win_rate', '.2%', 0.0, 1.0)} | "
        f"PF: {_num('profit_factor', '.3f', 0.0)} | "
        f"Expectancy: {_num('avg_r', '+.3f')}R | Max DD: "
        f"{_num('max_drawdown_r', '.2f')}R\n"
        f"Total: {_num('total_r', '+.2f')}R "
        f"(${_num('total_dollar', '+,.2f')})\n"
        f"TP hit rates: {tp_line}\n"
        f"Regime breakdown:\n{reg_line}\n"
        f"Resampling: NONE | Engine: MT5Runner (live code)\n"
        f"Elapsed: {w.get('elapsed_s', '?')}s"
    )


def send_telegram_summary(text: str, chat_id: str | None = None,
                          tg_call: str | None = None) -> dict:
    """Send ``text`` via the vault-backed tg-call. Returns
    ``{"sent": bool, "error": str | None}``. Never raises — a
    failed send is reported by the caller, never silently skipped.
    """
    import os
    import subprocess

    chat = chat_id or os.environ.get("GS_TELEGRAM_CHAT_ID") \
        or DEFAULT_TELEGRAM_CHAT_ID
    call = tg_call or os.environ.get("GS_TELEGRAM_TG_CALL")
    if not call:
        try:
            call = str(
                Path.home() / "workspace" / "custom-connectors"
                / "custom.legacy-telegram" / "bin" / "tg-call")
        except (RuntimeError, OSError):
            # No HOME/USERPROFILE (win9c): "never raises"
            # includes the path resolution, not just the spawn.
            return {"sent": False, "error": "tg-call not found"}
    try:
        proc = subprocess.run(
            [call, "--method", "sendMessage",
             "--data", json.dumps({"chat_id": chat, "text": text})],
            capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return {"sent": False, "error": "tg-call not found"}
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        # Type only: subprocess errors can echo chat/text args.
        return {"sent": False,
                "error": f"tg-call failed: {type(exc).__name__}"}
    try:
        payload = bfe._strict_json_obj(
            (proc.stdout or "{}").encode())
    except (ValueError, UnicodeDecodeError):
        payload = {}
    if proc.returncode == 0 and payload.get("ok") is True:
        return {"sent": True, "error": None}
    # Never echo raw stdout/stderr: a tg-call error naming
    # the bot token would land in results.json/Telegram.
    return {"sent": False,
            "error": f"tg-call rc={proc.returncode} "
                     f"(output withheld)"}


def write_data_report(report: dict, out: Path) -> dict:
    """Write report + JSON to ``data/`` (timestamped), as well as
    ``out/results.json``. Returns the paths written."""
    import datetime as _dt

    ts = _dt.datetime.now(_dt.timezone.utc).strftime(
        "%Y%m%d_%H%M%S_%f")
    data_dir = REPO_ROOT / "data"
    if data_dir.is_symlink() or out.is_symlink() \
            or any(a.is_symlink() for a in out.parents) \
            or any(a.is_symlink() for a in data_dir.parents):
        raise ValueError(
            "data/ or --out is a symlink — refusing to write "
            "the backtest report through it")
    data_dir.mkdir(parents=True, exist_ok=True)
    json_path = data_dir / f"mt5_backtest_results_{ts}.json"
    md_path = data_dir / f"mt5_backtest_report_{ts}.md"
    for _p in (json_path, md_path, out / "results.json"):
        if _p.is_symlink() or (_p.exists() and not _p.is_file()):
            raise ValueError(f"{_p} is a symlink/FIFO — refusing "
                             "to write through it")
    if not _write_report(json_path, json.dumps(
            bfe._json_safe(report), indent=2, default=str,
            allow_nan=False)):
        raise ValueError(f"{json_path} aliased — refusing")
    if not _write_report(md_path,
        "# GoldenSwing full-engine backtest\n\n"
        "Full engine, full window, full ticks. Live code as-is: "
        "all playbooks, all gates, nothing disabled, nothing tuned. "
        "Resampling: NONE.\n\n"
        + _reg_basis.basis_line("backtest_mt5_full.py")
        + "\n\n```\n" + build_telegram_summary(report)
        + "\n```\n\n"
        + "## Full report (JSON)\n\n"
        "See `" + json_path.name + "` in the same directory.\n"):
        raise ValueError(f"{md_path} aliased — refusing")
    if not _write_report(out / "results.json", json.dumps(
            bfe._json_safe(report), indent=2, default=str,
            allow_nan=False)):
        raise ValueError("results.json aliased — refusing")
    return {"json": str(json_path), "md": str(md_path)}


MIN_TICK_WINDOW_DAYS = 30
"""A full-engine tick backtest needs a real tick window.

Owner evidence (2026-10-16): the terminal returned only ~74k
ticks — about ONE day (M1 1394 rows, MN1 1 row, D1 3 rows) — and
the harness silently ran on it. A 1-day run must never be
reported as a 3-year / 10-month backtest. Below this threshold
the run BLOCKS unless --allow-short-tick-window is passed, in
which case the run is loudly labelled SHORT and the report is
tagged short_tick_window=True.
"""


def _print_frames(provenance: dict) -> None:
    """Print per-TF frame provenance.

    ``provenance`` mixes TF entries (dicts with rows/source) with
    run-level entries: ``window`` (dict), ``tick_window`` (dict),
    ``tick_coverage`` (STR), ``resampling`` (str),
    ``built_from_ticks`` (list). The 2026-10-16 crash was
    ``meta.get`` on the ``tick_coverage`` STRING. Only dict
    entries with a ``rows`` key are TF rows — everything else is
    skipped, never assumed to be a dict.
    """
    print("Frames (native, no resampling):")
    for tf, meta in provenance.items():
        if tf in ("window", "tick_window", "tick_coverage",
                  "resampling", "built_from_ticks"):
            continue
        if not isinstance(meta, dict) or "rows" not in meta:
            continue
        tag = " [built from MT5 ticks]" \
            if meta.get("built_from_ticks") else ""
        print(f"  {tf:4} {meta['rows']:>6} rows  {meta['source']}{tag}")
    if provenance.get("built_from_ticks"):
        print(f"  Built from ticks: "
              f"{', '.join(provenance['built_from_ticks'])}")
    print(f"  {provenance['resampling']}")


def _check_tick_window(provenance: dict, manifest: dict,
                       allow_short: bool,
                       allow_missing: bool = False) -> str | None:
    """Honest gate on the tick window. Returns an error string to
    BLOCK with, or None to proceed.

    The broker keeps bars back to 2023 but ticks only for a
    limited recent window. If the terminal returned only a few
    days of ticks (owner: ~1 day, 74,579 ticks), running the full
    engine on it and calling it a 3y backtest would be a lie.
    Block, and show the per-chunk fetch log so the owner can see
    WHICH chunks returned ticks (all-empty except the last chunk
    = broker/terminal tick-depth limit, not a code bug). With
    ``allow_short`` the run proceeds but is labelled SHORT.
    A missing window blocks too (allow_missing only for the
    labelled M1-proxy smoke path); a corrupt window always blocks.
    """
    tick_win = (provenance.get("tick_window")
                if isinstance(provenance, dict) else None)
    if tick_win is None:
        # Missing tick window blocks: there is no honest window
        # to label the run with.  Only the explicitly labelled
        # M1-proxy smoke path (allow_missing) proceeds — it then
        # refuses on missing ticks unless the proxy was asked for.
        if allow_missing:
            return None
        return ("BLOCKED — no tick window in the data provenance: "
                "a full-engine tick backtest cannot state what "
                "window it ran. Fetch real MT5 ticks, or re-run "
                "with --allow-m1-proxy for a labelled smoke run.")
    rows = tick_win.get("rows") if isinstance(tick_win, dict) else None
    t_start = t_end = pd.NaT
    try:
        t_start = pd.Timestamp(tick_win["start"])
        t_end = pd.Timestamp(tick_win["end"])
        if t_start.tzinfo is None:
            t_start = t_start.tz_localize("UTC")
        if t_end.tzinfo is None:
            t_end = t_end.tz_localize("UTC")
        days = (t_end - t_start).total_seconds() / 86400.0
    except Exception:
        days = float("nan")
    if not isinstance(tick_win, dict) or pd.isna(t_start) \
            or pd.isna(t_end) or not math.isfinite(days) or days <= 0 \
            or isinstance(rows, bool) or not isinstance(rows, int) \
            or rows <= 0 \
            or t_end > pd.Timestamp.now(tz="UTC") \
            + pd.Timedelta(days=1):
        # Corrupt window (junk dates, end <= start, NaT, no rows)
        # blocks even under --allow-short-tick-window: a SHORT
        # label cannot be honestly attached to a window that
        # cannot be read.
        return (f"BLOCKED — corrupt tick window {tick_win!r}: "
                f"cannot state what window a tick backtest ran.")
    days = (t_end - t_start).total_seconds() / 86400.0
    if days >= MIN_TICK_WINDOW_DAYS:
        return None
    if allow_short:
        return None
    chunks = (manifest.get("tick_chunks") or []
              if isinstance(manifest, dict) else [])
    chunk_lines = "\n".join(
        f"    {c.get('chunk_start')}..{c.get('chunk_end')}: "
        f"{c.get('rows', '?')} ticks ({c.get('mode', '?')})"
        + (f", returned {c.get('returned_start')}.."
           f"{c.get('returned_end')}"
           if c.get("returned_start") else "")
        for c in chunks if isinstance(c, dict)) \
        or "    (no per-chunk log — cache hit)"
    return (
        f"BLOCKED — tick window is only {days:.1f} days "
        f"({t_start}..{t_end}, {rows} ticks), below the "
        f"{MIN_TICK_WINDOW_DAYS}-day minimum for a full-engine "
        f"tick backtest. The terminal returned ticks only for "
        f"that short window — the broker/terminal tick history "
        f"is depth-limited, not a 3y tick store. Running the "
        f"full engine on it and calling it a 3y backtest would "
        f"be false.\n"
        f"  Per-chunk tick fetch:\n{chunk_lines}\n"
        f"  Re-run with --allow-short-tick-window for a loudly "
        f"labelled SHORT run (report tagged short_tick_window), "
        f"or run a bar-level backtest on the 3y bars instead."
    )


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)



def _hostile_parse(parser, argv, guard=None):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile25): non-list argv crashed, guard/argparse
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings \u2014 refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            _toks = guard(parser, argv) if guard else argv
            return parser.parse_args(_toks), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    ap.add_argument("--coverage", action=_OnceAction, nargs=0, const=True,
                    help="auto-fetch from MT5, report native per-TF "
                         "coverage and exit")
    ap.add_argument("--out", action=_OnceAction, type=str, default=None)
    # NO --days / --max-bars / --only-playbook on this path (owner
    # addendum: full window, full engine, all playbooks as-is).
    ap.add_argument("--allow-m1-proxy", action=_OnceAction, nargs=0, const=True,
                    help="smoke-run on labelled M1 tick approximation "
                         "when no real MT5 tick file exists")
    ap.add_argument("--allow-short-tick-window", action=_OnceAction, nargs=0, const=True,
                    help="run even when the terminal returned <30 days "
                         "of ticks, loudly labelled SHORT (report tagged "
                         "short_tick_window). Default: block — a 1-day "
                         "run must never be reported as a 3y backtest.")
    ap.add_argument("--symbol", action=_OnceAction, type=str, default=DEFAULT_SYMBOL,
                    help="MT5 broker symbol to fetch data for "
                         "(default: XAUUSDm — the owner's Exness "
                         "terminal lists gold as XAUUSDm, not XAUUSD)")
    ap.add_argument("--start", action=_OnceAction, type=str, default=None,
                    help="fetch window start (ISO, with --end)")
    ap.add_argument("--end", action=_OnceAction, type=str, default=None,
                    help="fetch window end (ISO, with --start)")
    ap.add_argument("--years", action=_OnceAction, type=_ascii_int, default=None,
                    help="fetch window length when --start/--end "
                         "are not given (default: 3)")
    ap.add_argument("--cache-dir", action=_OnceAction, type=str, default=None,
                    help="native cache dir (default: data/mt5_native)")
    ap.add_argument("--no-fetch", action=_OnceAction, nargs=0, const=True,
                    help="cache-only: never contact the MT5 terminal; "
                         "fail if the cache does not cover the window")
    ap.add_argument("--force-fetch", action=_OnceAction, nargs=0, const=True,
                    help="re-fetch from MT5 even if the cache covers "
                         "the window")
    ap.add_argument("--fetch-only", action=_OnceAction, nargs=0, const=True,
                    help="fetch from MT5 into the cache and exit")
    ap.add_argument("--no-telegram", action=_OnceAction, nargs=0, const=True,
                    help="do not export the summary to Telegram "
                         "(tests / local runs only — real runs send)")
    ap.add_argument("--terminal-path", action=_OnceAction, type=str, default=None,
                    help="pin MT5 initialize(path=...) to the RUNNING "
                         "terminal's terminal64.exe (default: "
                         "$MT5_TERMINAL_PATH, else bare initialize() — "
                         "which can attach to the wrong terminal and "
                         "return 0 bars despite the chart showing data)")
    ap.add_argument("--telegram-chat", action=_OnceAction, type=str, default=None,
                    help="Telegram chat id (default: "
                         "$GS_TELEGRAM_CHAT_ID or 5478650254)")
    args, _code = _hostile_parse(ap, argv)
    if _code is not None:
        return _code
    print(_reg_basis.basis_line("backtest_mt5_full.py"))
    for refusal in (_symbol_refusal(args.symbol),
                    _chat_refusal(args.telegram_chat)):
        if refusal is not None:
            print(refusal, file=sys.stderr)
            return 2
    if args.out is not None and args.out.strip() in ("", "-"):
        print("--out must not be empty", file=sys.stderr)
        return 2
    if args.cache_dir is not None and args.cache_dir.strip() in ("", "-"):
        print("--cache-dir must not be empty", file=sys.stderr)
        return 2
    for _flag, _val in (("--terminal-path", args.terminal_path),
                        ("--start", args.start),
                        ("--end", args.end)):
        if _val is not None and _val.strip() in ("", "-"):
            # Blank silently meant default terminal / window.
            print(f"{_flag} must not be empty", file=sys.stderr)
            return 2
    import re as _re
    for _flag, _val in (("--start", args.start),
                        ("--end", args.end)):
        if _val is not None and not _re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
                r"([T ][0-9]{2}:[0-9]{2}(:[0-9]{2})?Z?)?",
                _val.strip()):
            # Slash/compact/PM/offset respellings parse to a
            # window the operator never named (scripts8a):
            # 01/02/2026 is Jan 2 to pandas, Feb 1 to a human.
            print(f"{_flag} must be ISO YYYY-MM-DD[THH:MM[:SS]Z]: "
                  f"{_val!r}", file=sys.stderr)
            return 2
    # Flag conflicts were silently resolved by precedence: e.g.
    # --coverage --fetch-only ran coverage and never fetched,
    # --fetch-only --no-fetch fetched nothing and exited 0.
    conflicts = []
    if args.coverage and args.fetch_only:
        conflicts.append("--coverage with --fetch-only")
    if args.fetch_only and args.no_fetch:
        conflicts.append("--fetch-only with --no-fetch")
    if args.no_fetch and args.force_fetch:
        conflicts.append("--no-fetch with --force-fetch")
    if args.coverage and (args.out or args.allow_m1_proxy
                          or args.allow_short_tick_window
                          or args.telegram_chat):
        conflicts.append("--coverage with run-only flags "
                         "(--out/--allow-*/--telegram-chat)")
    if args.fetch_only and (args.out or args.allow_m1_proxy
                            or args.allow_short_tick_window
                            or args.telegram_chat):
        conflicts.append("--fetch-only with run-only flags "
                         "(--out/--allow-*/--telegram-chat)")
    if (args.coverage or args.fetch_only) and args.no_telegram:
        # Neither mode sends a summary: --no-telegram was
        # silently ignored (scripts8a).
        conflicts.append("--coverage/--fetch-only with "
                         "--no-telegram")
    if args.no_telegram and args.telegram_chat:
        conflicts.append("--no-telegram with --telegram-chat "
                         "(chat would be ignored)")
    if conflicts:
        print("conflicting flags: " + "; ".join(conflicts),
              file=sys.stderr)
        return 2
    if args.coverage:
        return _print_coverage(args)
    if args.fetch_only:
        _ensure_data(args)
        return 0

    out = Path(args.out) if args.out else Path(
        __import__("tempfile").mkdtemp(prefix="mt5_native_bt_"))
    refusal = bfe._out_refusal(out)
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    print(f"out: {out}")

    _start, _end, manifest = _ensure_data(args)
    cache = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    try:
        frames, provenance = load_native_frames(cache, args.symbol)
    except MissingNativeData as exc:
        print(f"BLOCKED — {exc}", file=sys.stderr)
        return 3
    _print_frames(provenance)
    short_window = _check_tick_window(
        provenance, manifest, args.allow_short_tick_window,
        allow_missing=args.allow_m1_proxy)
    if short_window is not None:
        print(short_window, file=sys.stderr)
        return 3
    if (isinstance(provenance.get("tick_window"), dict)
            and args.allow_short_tick_window):
        _tw = provenance["tick_window"]
        try:
            _days = (pd.Timestamp(_tw["end"])
                     - pd.Timestamp(_tw["start"])).total_seconds() / 86400.0
        except Exception:
            _days = None
        if _days is not None and _days < MIN_TICK_WINDOW_DAYS:
            print(f"WARNING: SHORT TICK WINDOW — { _days:.1f} days "
                  f"({_tw['start']}..{_tw['end']}). Labelled SHORT run, "
                  f"NOT a 3y backtest. Report tagged short_tick_window.")

    dxy = bfe._load_csv(bfe.DATA_DIR / "DOLLAR_H1_2y.csv")
    # FULL WINDOW: the whole tick window runs — no --days slice,
    # no --max-bars cap, no sampling. run() below consumes EVERY
    # tick (max_ticks=len(ticks)) for as long as it needs.
    start = pd.Timestamp(provenance["window"]["start"])
    end_open = pd.Timestamp(provenance["window"]["end"])
    print(f"window: {start} -> {end_open}")

    try:
        ticks = load_native_ticks(cache, args.symbol)
        tick_provenance = "real_mt5_ticks"
        print(f"ticks: {len(ticks):,} real MT5 ticks")
    except MissingNativeData:
        if not args.allow_m1_proxy:
            print("BLOCKED — no MT5 tick file. The backtest "
                  "auto-fetches ticks from the running MT5 terminal; "
                  "if the fetch returned no ticks, the fetch error "
                  "carries diagnostics (terminal / symbol / probe). "
                  "Re-run with --allow-m1-proxy for a labelled "
                  "smoke run.",
                  file=sys.stderr)
            return 3
        print("WARNING: NO REAL MT5 TICKS — smoke run on M1 proxy "
              "(intra-minute path invented). NOT a tick backtest.")
        ticks = ticks_from_m1(
            frames["M1"][(frames["M1"].index >= start)
                         & (frames["M1"].index <= end_open)])
        tick_provenance = "m1_proxy_NOT_real_ticks"
    ticks = [t for t in ticks
             if start <= pd.Timestamp(t["time"]) <= end_open]
    print(f"ticks in window: {len(ticks):,}")
    if not ticks:
        print("BLOCKED — no ticks inside the run window; "
              "nothing to backtest.", file=sys.stderr)
        return 3

    clock = bfe.SimClock()
    clock.now = start
    broker = bfe.SimBroker()
    feed = bfe.SimFeed(broker, frames, dxy, start, ticks)
    executor = bfe.SimExecutor(broker)
    cfg = MT5RunnerConfig(
        # NOTE: the engine's instrument label stays the engine
        # default (XAUUSD). --symbol is the BROKER symbol the data
        # was fetched under (XAUUSDm on Exness) — the same gold,
        # different broker suffix. Playbook validation is on the
        # instrument (XAUUSD), not the broker suffix, so the runner
        # label must not become XAUUSDm. Live runner config is
        # untouched.
        journal_path=out / "mt5_journal.jsonl",
        risk_state_path=out / "mt5_risk.json",
        kill_switch_path=out / "mt5_KILL",
        tick_interval=0.0, poll_commands=False, tick_log=False,
        charts_dir=out / "mt5_charts", reconcile_every_ticks=1,
        news_pause_enabled=False)
    # NO playbook picking: cfg.execute_playbooks stays at the
    # engine default — ALL playbooks, ALL gates, exactly as live.
    # Nothing disabled (mean reversion included), nothing tuned.
    news = NewsCalendar(cache_path=out / "news_cache.json",
                        fetcher=bfe._no_network,
                        clock=lambda: clock.now_dt())
    runner = MT5Runner(cfg, feed=feed, executor=executor, senders=[],
                       news_calendar=news)
    if type(runner.journal) is TradeJournal:
        runner.journal.__class__ = _BasisJournal
    elif type(runner.journal) is not _BasisJournal:
        raise RuntimeError(
            "runner journal is not the exact "
            "TradeJournal: refusing to run with "
            "unstamped close records")
    runner.guards._today_fn = clock.now_date  # noqa: SLF001 - driver
    real_time = time.time
    time.time = clock.now_ts
    try:
        t0 = time.perf_counter()
        stats = runner.run(max_ticks=len(ticks))
        elapsed = time.perf_counter() - t0
    finally:
        time.time = real_time
    print(f"run: {elapsed:.1f}s wall | stats: {stats}")

    try:
        report = _reg_basis.stamp_nested_basis(
            "backtest_mt5_full.py",
            bfe.analyze(out / "mt5_journal.jsonl", runner, stats,
                             frames, broker, ticks))
    except ValueError as exc:
        print(f"basis stamp refused: {exc}", file=sys.stderr)
        return 2
    report["data_provenance"] = provenance
    report["data_provenance"]["ticks"] = tick_provenance
    report["data_provenance"]["fetch"] = manifest.get("source")
    report["data_provenance"]["fetch_window"] = {
        "start": str(_start), "end": str(_end)}
    report["data_provenance"]["symbol"] = args.symbol
    report["data_provenance"]["dxy"] = "DOLLAR_H1_2y.csv (OANDA DXY H1)"
    report["window"] = {"start": str(start), "end_open": str(end_open),
                        "ticks": len(ticks), "elapsed_s": round(elapsed, 1),
                        "full_run": True,
                        "playbooks": "all as-is (no picking, "
                                     "no disabling, no tuning)"}
    # A short-window run that proceeded via --allow-short-tick-window
    # is tagged, never reported as a full-window backtest.
    _tw2 = provenance.get("tick_window")
    if isinstance(_tw2, dict):
        try:
            _d2 = (pd.Timestamp(_tw2["end"])
                   - pd.Timestamp(_tw2["start"])).total_seconds() / 86400.0
        except Exception:
            _d2 = None
        report["short_tick_window"] = bool(
            _d2 is not None and _d2 < MIN_TICK_WINDOW_DAYS
            and args.allow_short_tick_window)
    else:
        report["short_tick_window"] = False
    # Report + JSON to data/ (timestamped) as well as out/results.json.
    report["report_files"] = write_data_report(report, out)
    bfe.print_report(report, script="backtest_mt5_full.py")

    # TELEGRAM EXPORT (owner addendum): real-tick full runs only.
    # M1-proxy smoke runs never send — their numbers are not a
    # tick backtest and must never land in the owner's Telegram
    # as if they were. Same for SHORT-tick-window runs: a 1-day
    # summary must never arrive as if it were a full backtest.
    if report.get("short_tick_window"):
        print("Telegram: skipped (SHORT tick window — labelled run, "
              "not a full backtest).")
        report["telegram"] = {"sent": False,
                              "error": "skipped: short tick window"}
        report["report_files"] = write_data_report(report, out)
    elif tick_provenance == "real_mt5_ticks" and not args.no_telegram:
        tg = send_telegram_summary(build_telegram_summary(report),
                                   chat_id=args.telegram_chat)
        report["telegram"] = tg
        if tg["sent"]:
            print("Telegram: backtest summary sent.")
        else:
            print(f"TELEGRAM EXPORT FAILED: {tg['error']} — "
                  f"summary NOT delivered. Report still in "
                  f"{report['report_files']['json']}",
                  file=sys.stderr)
        # Re-write with the telegram outcome recorded.
        report["report_files"] = write_data_report(report, out)
    elif tick_provenance != "real_mt5_ticks":
        print("Telegram: skipped (M1-proxy smoke run — not a "
              "real-tick backtest).")
        report["telegram"] = {"sent": False,
                              "error": "skipped: m1_proxy smoke run"}
        report["report_files"] = write_data_report(report, out)
    else:
        report["telegram"] = {"sent": False,
                              "error": "skipped: --no-telegram"}
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
