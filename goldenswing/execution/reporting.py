"""Shared paper-book stats + report-file generation.

The numbers behind the Telegram ``/report`` command and
``scripts/paper_report.py`` (stdout) come from exactly one place: this
module reads the append-only journal and the versioned
``data/measured_oos.json`` records.  Nothing is hardcoded — a report is
only as fresh as the journal it was generated from.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .learning import TradeJournal, _join_open_close, known_pnl

#: Where /report writes its document (overwritten each run).
REPORTS_DIRNAME = "reports"


def _finite(value) -> float | None:
    """Finite float or None — a corrupt read is absent data,
    never a number that poisons an aggregate or renders +nanR."""
    if isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _r_of(row) -> float | None:
    return _finite(row.get("r_net")) if isinstance(row, dict) else None


def _use_index(journal) -> bool:
    """True when the journal's incremental index is ready to
    answer — the fast path.  Refreshes it first (incremental:
    only bytes appended since the last refresh).  A journal
    without an index, or one still building it, answers False
    and the caller runs the exact old full scan."""
    refresh = getattr(journal, "refresh_index", None)
    if not callable(refresh):
        return False
    try:
        refresh()
    except Exception:  # noqa: BLE001 - refresh failure falls back
        # to the full scan
        return False
    return bool(getattr(journal, "index_ready", False))


def iter_paper_trades(journal: TradeJournal) -> list[dict]:
    """Closed paper trades, each joined to its open record.

    Every record carries: alert_id, ticket, playbook, direction, score,
    entry, stop, volume, risk_money, exit, reason, pnl_money, r_net,
    hold_bars, opened_ts, closed_ts.  Sorted oldest-first.

    The journal's incremental index answers this in O(trades)
    when it is ready (the fold is the same one below, run once
    per record ever); otherwise one streaming pass over the
    journal (``iter_records``): the joined list is the only
    thing retained. The journal is append-only, so an open
    always precedes its close; a close for an unknown alert is
    dropped, as before.
    """
    if _use_index(journal) and not journal.index_closed_truncated():
        trades = journal.index_closed_trades()
        trades.sort(key=lambda t: t["closed_ts"] or "")
        return trades
    opens: dict = {}
    trades: list[dict] = []
    for r in journal.iter_records():
        if r.get("type") == "open":
            opens[r["alert_id"]] = r
        elif r.get("type") == "close" and r.get("alert_id") in opens:
            trades.append(_join_open_close(opens.pop(r["alert_id"]), r))
    trades.sort(key=lambda t: t["closed_ts"] or "")
    return trades


def open_positions(journal: TradeJournal) -> list[dict]:
    """Opens with no matching close — the paper book's live risk.

    The index answers in O(opens) when ready; otherwise one
    streaming pass over the journal (``iter_records``): only the
    opens and their close-marks are retained, never the journal.
    """
    if _use_index(journal):
        return journal.index_open_positions()
    opens: dict = {}
    for r in journal.iter_records():
        if r.get("type") == "open":
            opens[r["alert_id"]] = r
        elif r.get("type") == "close":
            opens.pop(r.get("alert_id"), None)
    return list(opens.values())


def trade_book_scan(journal: TradeJournal, today: str
                    ) -> tuple[list[dict], list[dict], int]:
    """One streaming pass for /status: today's closed trades + open
    positions.

    Returns ``(closed_today, opens, bad_lines)``. ``closed_today``
    are the joined trade dicts (same shape as
    :func:`iter_paper_trades`) whose ``closed_ts`` falls on
    ``today`` (a UTC date string); ``opens`` are the open records
    with no matching close. Memory is O(open trades + today's
    closes), never O(journal): the scan keeps one record at a time
    plus the opens it still needs to join. This is the helper
    ``_mt5_status`` uses so the old three-full-loads shape
    (positions, trades, opens) cannot recur.

    The index answers from its folded state when ready — no
    scan at all; otherwise the streaming pass below.
    """
    if _use_index(journal):
        todays = [t for t in journal.index_closed_trades()
                  if (t.get("closed_ts") or "")[:10] == today]
        todays.sort(key=lambda t: t["closed_ts"] or "")
        return (todays, journal.index_open_positions(),
                journal.index_bad_lines())
    opens: dict = {}
    todays: list[dict] = []
    for r in journal.iter_records():
        if r.get("type") == "open":
            opens[r["alert_id"]] = r
        elif r.get("type") == "close":
            aid = r.get("alert_id")
            if aid in opens:
                joined = _join_open_close(opens.pop(aid), r)
                if (r.get("ts") or "")[:10] == today:
                    todays.append(joined)
    todays.sort(key=lambda t: t["closed_ts"] or "")
    return todays, list(opens.values()), \
        getattr(journal, "last_read_bad_lines", 0)


def _stats(rows: list[dict]) -> dict:
    n = len(rows)
    if n == 0:
        return {"trades": 0}
    rs = [r for r in (_r_of(row) for row in rows) if r is not None]
    wins = [r for r in rs if r > 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(r for r in rs if r <= 0))
    total_pnl, pnl_unknown = known_pnl(rows)
    return {
        "trades": n,
        "win_rate": 100.0 * len(wins) / len(rs) if rs else 0.0,
        "total_r": sum(rs),
        "avg_r": sum(rs) / len(rs) if rs else 0.0,
        "pf": gross_win / gross_loss if gross_loss > 0 else float("inf"),
        "total_pnl": total_pnl,
        "pnl_unknown": pnl_unknown,
        "r_unknown": n - len(rs),
    }


class _Agg:
    """Streaming trade-stats accumulator: O(1) memory."""

    def __init__(self):
        self.n = 0; self.wins = 0; self.total_r = 0.0
        self.gross_win = 0.0; self.gross_loss = 0.0
        self.total_pnl = 0.0; self.pnl_unknown = 0
        self.r_unknown = 0; self.r_n = 0

    def add(self, t: dict) -> None:
        self.n += 1
        r = _r_of(t)
        if r is None:
            self.r_unknown += 1
        else:
            self.r_n += 1; self.total_r += r
            if r > 0:
                self.wins += 1; self.gross_win += r
            else:
                self.gross_loss += abs(r)
        pnl = _finite(t.get("pnl_money")) if isinstance(t, dict) else None
        if pnl is None:
            self.pnl_unknown += 1
        else:
            self.total_pnl += pnl

    def stats(self) -> dict:
        if self.n == 0:
            return {"trades": 0}
        return {
            "trades": self.n,
            "win_rate": (100.0 * self.wins / self.r_n
                         if self.r_n else 0.0),
            "total_r": self.total_r,
            "avg_r": self.total_r / self.r_n if self.r_n else 0.0,
            "pf": self.gross_win / self.gross_loss
                  if self.gross_loss > 0 else float("inf"),
            "total_pnl": self.total_pnl,
            "pnl_unknown": self.pnl_unknown,
            "r_unknown": self.r_unknown,
        }


def _scan(journal, *, today: str | None = None,
          recent_n: int = 0) -> dict:
    """ONE streaming pass: per-playbook + book aggregates,
    today's closes, recent closes, open positions. Memory
    O(opens + today + recent), never O(journal)."""
    from collections import deque
    per_pb: dict[str, _Agg] = {}
    book = _Agg(); todays: list[dict] = []
    recent: deque = deque(maxlen=recent_n or None)
    opens: dict = {}
    for r in journal.iter_records():
        if r.get("type") == "open":
            opens[r["alert_id"]] = r
        elif r.get("type") == "close" and r.get("alert_id") in opens:
            t = _join_open_close(opens.pop(r["alert_id"]), r)
            per_pb.setdefault(t["playbook"], _Agg()).add(t)
            book.add(t)
            if today and (t.get("closed_ts") or "")[:10] == today:
                todays.append(t)
            if recent_n:
                recent.append(t)
    return {
        "per_playbook": {pb: a.stats()
                         for pb, a in sorted(per_pb.items())},
        "book": book.stats(),
        "open_count": len(opens),
        "opens": list(opens.values()),
        "todays": todays,
        "recent": list(recent),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "journal": str(getattr(journal, "path", "")),
    }


def recent_trades(journal: TradeJournal, n: int) -> list[dict]:
    """Last n closed trades, bounded memory (index window or
    streaming deque — never the whole book)."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return []
    if n <= 0:
        return []
    if _use_index(journal):
        trades = journal.index_closed_trades()
        trades.sort(key=lambda t: t["closed_ts"] or "")
        return trades[-n:]
    return _scan(journal, recent_n=n)["recent"]


def report_bundle(journal: TradeJournal, today: str) -> dict:
    """Stats + today + recent + opens in ONE pass (/report,
    harvest — replaces the old triple full-load)."""
    return _scan(journal, today=today, recent_n=10)



def paper_book_stats(journal: TradeJournal) -> dict:
    """Per-playbook + whole-book stats, one streaming pass,
    aggregates only — trades are never retained."""
    scan = _scan(journal)
    return {k: scan[k] for k in
            ("per_playbook", "book", "open_count",
             "generated_utc", "journal")}


def load_measured_oos(path: str | Path | None = None) -> list[dict]:
    """Versioned measured OOS records (never hardcoded in logic)."""
    p = Path(path) if path else \
        Path(__file__).resolve().parents[2] / "data" / "measured_oos.json"
    if not p.exists():
        return []
    try:
        rows = json.loads(p.read_text(encoding="utf-8")).get("rows", [])
    except (json.JSONDecodeError, AttributeError, OSError):
        return []
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict)]


def _fmt(value, fmt="{:+.2f}") -> str:
    v = _finite(value)
    return "n/a" if v is None else fmt.format(v)


def render_report_markdown(stats: dict, measured_oos: list[dict] | None,
                           trades: list[dict] | None = None) -> str:
    """The /report document body."""
    lines = [
        "# GoldenSwing paper book — report",
        "",
        f"Generated (UTC): {stats.get('generated_utc', '?')}",
        f"Journal: {stats.get('journal', '?')}",
        "",
        "## Paper book (journal, closed trades)",
        "",
        "| playbook | trades | win% | +R | avgR | PF | pnl |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for pb, s in stats["per_playbook"].items():
        if s["trades"] == 0:
            continue
        lines.append(
            f"| {pb} | {s['trades']} | {s['win_rate']:.0f} | "
            f"{s['total_r']:+.2f} | {s['avg_r']:+.2f} | "
            f"{_pf_fmt(s['pf'])} | {s['total_pnl']:+.2f} |")
    b = stats["book"]
    if b["trades"]:
        lines.append(
            f"| **book** | **{b['trades']}** | **{b['win_rate']:.0f}** | "
            f"**{b['total_r']:+.2f}** | **{b['avg_r']:+.2f}** | "
            f"**{_pf_fmt(b['pf'])}** | **{b['total_pnl']:+.2f}** |")
    else:
        lines.append("| (no closed paper trades yet) | | | | | | |")
    if b.get("r_unknown"):
        lines.append(
            f"R unknown for {b['r_unknown']} closed trade(s) — "
            "excluded from every R total above, never booked 0R.")
    if b.get("pnl_unknown"):
        lines.append(
            f"PnL unknown for {b['pnl_unknown']} closed trade(s) — "
            "excluded from every pnl total above, never booked $0.")
    lines += [
        "",
        f"Open positions: {stats.get('open_count', 0)}",
        "",
        "## Measured out-of-sample (experiment records)",
        "",
        "From `data/measured_oos.json` — provenance on each row:",
        "",
    ]
    for row in measured_oos or []:
        if not isinstance(row, dict):
            continue
        ret = _finite(row.get("oos_return_pct"))
        ret_txt = f"{ret:+.2f}%" if ret is not None else \
            f"{(_finite(row.get('oos_total_r')) or 0.0):+.1f}R"
        lines.append(
            f"- **{row.get('playbook', '?')}** ({row.get('variant', '?')}): "
            f"{row.get('oos_trades', '?')} OOS trades, {ret_txt}, "
            f"PF {_fmt(row.get('oos_pf'))} — {row.get('status', '?')} "
            f"[{row.get('source', '?')}]")
    if not (measured_oos or []):
        lines.append("(no measured-OOS records found)")
    if trades:
        lines += ["", "## Last closed trades", ""]
        for t in trades[-10:]:
            if not isinstance(t, dict):
                continue
            d = _finite(t.get("direction")) or 0
            side = "LONG" if d > 0 else "SHORT" if d < 0 else "FLAT?"
            r = _r_of(t)
            r_s = f"{r:+.2f}R" if r is not None else "R unknown"
            lines.append(
                f"- {t.get('closed_ts') or '?'} {t.get('playbook', '?')} "
                f"{side} {r_s} ({t.get('reason', '?')})")
    lines += [
        "",
        "---",
        "Promotion bar: ≥50 OOS trades per sleeve + stability "
        "(CONFLUENCE.md checklist).",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------- daily/weekly recap
# A recap is the disciplined caller's update: EVERY closed trade in
# the window, wins AND losses, listed individually — never a
# wins-only highlight reel.  The journal already records all trades;
# the recap must not hide the losers.


def _parse_ts(value) -> datetime | None:
    """Journal ts (ISO) -> aware datetime; None when unparseable."""
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts


def recap_trades(journal: TradeJournal, *, since: datetime,
                 until: datetime) -> list[dict]:
    """Closed trades whose close timestamp falls in [since, until)."""
    out = []
    for t in iter_paper_trades(journal):
        ts = _parse_ts(t.get("closed_ts"))
        if ts is not None and since <= ts < until:
            out.append(t)
    return out


def _pf_fmt(pf: float) -> str:
    if pf == float("inf"):
        return "∞"
    v = _finite(pf)
    return "n/a" if v is None else f"{v:.2f}"


def render_recap_markdown(trades: list[dict], *, title: str,
                          window_label: str) -> str:
    """Recap document: totals + per-playbook + EVERY trade.

    Losses are listed with the wins, in the same table, with the
    same detail — a recap that hides losers is a lie by omission.
    """
    lines = [
        f"# GoldenSwing recap — {title}",
        "",
        f"Window (UTC): {window_label}",
        "",
    ]
    stats = _stats(trades)
    if stats["trades"] == 0:
        lines.append("(no closed trades in this window)")
        lines.append("")
        return "\n".join(lines)
    wins = sum(1 for t in trades if (_r_of(t) or 0) > 0)
    losses = sum(1 for t in trades if (_r_of(t) or 0) < 0)
    lines += [
        f"Trades: {stats['trades']} · Wins: {wins} · "
        f"Losses: {losses} · Win%: {stats['win_rate']:.0f} · "
        f"Total: {stats['total_r']:+.2f}R · PF: "
        f"{_pf_fmt(stats['pf'])} · PnL: {stats['total_pnl']:+.2f}"
        + (f" (+{stats['pnl_unknown']} trade(s) PnL unknown, "
           "excluded)" if stats.get("pnl_unknown") else ""),
        "",
        "## Per playbook",
        "",
        "| playbook | trades | win% | +R | avgR | PF |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    by_pb: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        by_pb[str(t.get("playbook", "?")) if isinstance(t, dict) else "?"].append(t)
    for pb, rows in sorted(by_pb.items()):
        s = _stats(rows)
        lines.append(
            f"| {pb} | {s['trades']} | {s['win_rate']:.0f} | "
            f"{s['total_r']:+.2f} | {s['avg_r']:+.2f} | "
            f"{_pf_fmt(s['pf'])} |")
    lines += [
        "",
        "## All closed trades — wins AND losses, nothing hidden",
        "",
    ]
    for t in trades:
        if not isinstance(t, dict):
            continue
        d = _finite(t.get("direction")) or 0
        side = "LONG" if d > 0 else "SHORT" if d < 0 else "FLAT?"
        r = _r_of(t)
        mark = "✅" if (r or 0) > 0 else "❌" if (r or 0) < 0 else "➖"
        pnl = _finite(t.get("pnl_money"))
        pnl_s = "pnl unknown" if pnl is None else f"pnl {pnl:+.2f}"
        r_s = f"{r:+.2f}R" if r is not None else "R unknown"
        lines.append(
            f"- {mark} {t.get('closed_ts') or '?'} "
            f"{t.get('playbook', '?')} {side} "
            f"{r_s} ({t.get('reason', '?')}) {pnl_s}")
    lines.append("")
    return "\n".join(lines)


#: English month abbreviations for display labels — a pinned
#: table, never the process locale (renders must not drift with
#: the host's language settings).
_MONTH_ABBR = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def monthly_target_progress(journal: TradeJournal, day, *,
                            target: float) -> dict:
    """Month-to-date realized P&L vs the owner's monthly target.

    The window is the UTC calendar month containing ``day``,
    from its first instant through the end of ``day`` — computed
    with the SAME ``recap_trades`` + ``_stats`` machinery the
    daily recap renders, so the desk card, the recap image and
    the recap text can never disagree about the month's number.

    ``month_pct`` is signed and UNCLAMPED: a month past target
    reads over 100, a losing month reads negative — a progress
    bar clamps its fill to the track, the number never lies.
    The target is display-only (the owner's ``monthly_target``
    live-config key); nothing here gates anything.
    """
    start = datetime(day.year, day.month, 1, tzinfo=timezone.utc)
    end = datetime(day.year, day.month, day.day,
                   tzinfo=timezone.utc) + timedelta(days=1)
    trades = recap_trades(journal, since=start, until=end)
    stats = _stats(trades)
    pnl = _finite(stats.get("total_pnl")) or 0.0
    tgt = _finite(target) or 0.0
    return {
        "monthly_target": tgt,
        "month_pnl": pnl,
        "month_pnl_unknown": int(stats.get("pnl_unknown", 0)),
        "month_trades": int(stats.get("trades", 0)),
        "month_pct": (100.0 * pnl / tgt) if tgt > 0 else None,
        "month_label": f"{_MONTH_ABBR[day.month]} {day.year}",
    }


def build_daily_recap(journal: TradeJournal, day, *,
                      monthly_target: float | None = None) -> str:
    """Recap for one UTC calendar day (``day``: a ``date``).

    With ``monthly_target`` set (the owner's display-only live
    config), one line is appended: the month-to-date progress
    toward it, from :func:`monthly_target_progress` — the same
    numbers the day's desk / recap images draw.  Unset (the
    default) the text is exactly what it has always been."""
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    trades = recap_trades(journal, since=start, until=end)
    text = render_recap_markdown(
        trades, title=f"daily — {day.isoformat()}",
        window_label=f"{start.date().isoformat()} (UTC calendar day)")
    if monthly_target is None:
        return text
    prog = monthly_target_progress(journal, day, target=monthly_target)
    pct = prog["month_pct"]
    pct_s = f"{pct:+.0f}%" if pct is not None else "n/a"
    line = (f"Month target ({prog['month_label']}): "
            f"{prog['month_pnl']:+,.2f} of "
            f"{prog['monthly_target']:,.2f} — {pct_s} · "
            f"{prog['month_trades']} closed trades this month"
            + (f" (+{prog['month_pnl_unknown']} PnL unknown, "
               "excluded)" if prog.get("month_pnl_unknown") else ""))
    return text + line + "\n"


def build_weekly_recap(journal: TradeJournal, week_start) -> str:
    """Recap for one Mon–Sun UTC week (``week_start``: Monday date)."""
    start = datetime(week_start.year, week_start.month, week_start.day,
                     tzinfo=timezone.utc)
    end = start + timedelta(days=7)
    trades = recap_trades(journal, since=start, until=end)
    return render_recap_markdown(
        trades, title=f"weekly — {start.date().isoformat()}",
        window_label=f"{start.date().isoformat()} -> "
                     f"{(end - timedelta(days=1)).date().isoformat()} "
                     f"(UTC Mon–Sun week)")


def daily_recap_image_stats(journal: TradeJournal, day, *,
                            vitals: dict | None = None,
                            open_count: int | None = None) -> dict:
    """Tile data for the bento daily-recap image (charts/recap.py).

    The journal numbers are the SAME stats the text recap renders
    (``recap_trades`` + ``_stats`` over the same window), so the
    image and the text can never disagree.  ``vitals`` is the
    runner's ``account_vitals()`` dict (or None): when it is not
    ``ok``, equity / balance / drawdown stay None and the image
    renders those tiles unavailable — never 0.00 (the /health
    vitals doctrine).  ``open_count`` is the live position count at
    send time (None when no read was possible).  A win rate over
    zero closed trades is undefined -> None, not 0%.
    """
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    trades = recap_trades(journal, since=start, until=end)
    stats = _stats(trades)
    n = int(stats.get("trades", 0))
    wins = sum(1 for t in trades if (_r_of(t) or 0) > 0)
    out: dict = {
        "day": day.isoformat(),
        "trades": n,
        "wins": wins,
        "losses": n - wins,
        "pnl": _finite(stats.get("total_pnl")) or 0.0,
        "pnl_unknown": int(stats.get("pnl_unknown", 0)),
        "r_net": _finite(stats.get("total_r")) or 0.0,
        "win_rate": (_finite(stats.get("win_rate")) if n else None),
        "open_positions": (max(0, int(open_count))
                           if _finite(open_count) is not None
                           else None),
        "equity": None,
        "balance": None,
        "currency": "",
        "drawdown_pct": None,
        "drawdown_limit": 0.15,
        "halted": False,
        "halt_reason": "",
    }
    if isinstance(vitals, dict) and vitals.get("ok"):
        out["equity"] = _finite(vitals.get("equity"))
        out["balance"] = _finite(vitals.get("balance"))
        out["currency"] = str(vitals.get("currency") or "")
        out["drawdown_pct"] = _finite(vitals.get("drawdown_pct"))
        _lim = _finite(vitals.get("limit_pct"))
        if _lim is not None and _lim > 0:
            out["drawdown_limit"] = _lim
        out["halted"] = bool(vitals.get("halted"))
        out["halt_reason"] = str(vitals.get("halt_reason") or "")
    return out


def recap_for_period(journal: TradeJournal, period: str) -> str:
    """Recap for the trailing window: ``daily`` = last 24h,
    ``weekly`` = last 7d (used by /recap)."""
    now = datetime.now(timezone.utc)
    if period == "weekly":
        trades = recap_trades(journal, since=now - timedelta(days=7),
                              until=now)
        return render_recap_markdown(
            trades, title="weekly — last 7 days",
            window_label="trailing 7 days to now (UTC)")
    trades = recap_trades(journal, since=now - timedelta(days=1),
                          until=now)
    return render_recap_markdown(
        trades, title="daily — last 24 hours",
        window_label="trailing 24 hours to now (UTC)")


def build_report_file(journal: TradeJournal, *,
                      out_dir: str | Path | None = None,
                      measured_oos: list[dict] | None = None,
                      name: str | None = None) -> Path:
    """Write the /report markdown document; return its path."""
    root = Path(__file__).resolve().parents[2]
    out = Path(out_dir) if out_dir else root / "data" / REPORTS_DIRNAME
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = out / (name or f"goldenswing-report-{stamp}.md")
    bundle = report_bundle(
        journal, datetime.now(timezone.utc).date().isoformat())
    stats = bundle
    trades = bundle["recent"]
    if measured_oos is None:
        measured_oos = load_measured_oos()
    path.write_text(
        render_report_markdown(stats, measured_oos, trades),
        encoding="utf-8")
    return path
