"""Per-day tick CSV logging + tick-history export for the MT5 engine.

Ticks are logged EXACTLY as seen from the terminal — no resampling,
no fabrication, no filling.  One file per UTC day::

    data/mt5_ticks_YYYYMMDD.csv   (symbol,time,bid,ask,tick_volume,real_volume,spread)

Warehouse integrity (§3.11, from the 2026-10-27 finding): the day
file must be ONE LABELED, MONOTONIC series.  That day's file mixed
two price series with no symbol column (four rows stamped 19:40:00
carrying bids 4002.79–4003.02 AND 4062.72, the live-trade price),
and concatenated an evening segment with a full day starting at
midnight (one inversion) — not replay-grade.  The logger therefore
enforces, at the write path:

- every row is stamped with the logger's symbol, and a tick
  carrying a DIFFERENT symbol is refused (never mixed in);
- a tick older than the day's last written tick is refused
  (monotonic append — the tail is seeded from the existing file
  on open, so a restart cannot append an inversion either);
- a same-timestamp print farther than
  :data:`DIVERGENT_DUPLICATE_FRACTION` from the last print at that
  timestamp is refused (a divergent duplicate — one series does
  not jump $60 inside one timestamp while its neighbours move
  $0.23).

Refusals are counted on the logger (``dropped_foreign`` /
``dropped_out_of_order`` / ``dropped_divergent``), never silent,
and never raise into the tick loop.  A day file keeps the column
shape it was created with for its whole life (legacy files retire
via the retention bound); rows are written in the file's own
column order and the guards apply to legacy files identically.

``export_tick_history`` pulls N days of terminal tick history via
``copy_ticks_range`` (``feed.ticks_range``) into the same CSV shape for
backtesting.  History rows carry the terminal's own tick volume;
``real_volume`` is 0 when the terminal does not report it (most
metals) — callers must check, never assume.
"""
from __future__ import annotations

import csv
import io
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

TICK_CSV_COLUMNS = ("symbol", "time", "bid", "ask", "tick_volume",
                    "real_volume", "spread")

#: The pre-integrity column layout (no symbol label).  Files
#: created before the fix keep this shape until retention retires
#: them; the logger detects it from the header on open.
LEGACY_TICK_CSV_COLUMNS = ("time", "bid", "ask", "tick_volume",
                           "real_volume", "spread")

#: Same-timestamp divergence bound: a print at the same timestamp
#: as the previous row whose bid is farther than this fraction of
#: price (floored absolutely) is not the same series.  An integrity
#: bound for the warehouse, not a market claim — live management
#: never reads these CSVs, so a refused print costs nothing
#: operationally.
DIVERGENT_DUPLICATE_FRACTION = 0.0025
DIVERGENT_DUPLICATE_FLOOR = 1.0

#: Default tick-CSV retention: 30 UTC days of tick files.  A month
#: of replay/backtest material; positions held longer are protected
#: separately by TickLogger.prune's keep_since_day (their open day
#: onward is never evicted while they are open).
TICK_CSV_RETAIN_DAYS = 30


def tick_csv_day(name: str) -> str | None:
    """UTC day (``YYYYMMDD``) of a tick-CSV filename, else None.

    Only the logger's own ``mt5_ticks_YYYYMMDD.csv`` shape matches;
    anything else is never a prune candidate.
    """
    if not name.startswith("mt5_ticks_") or not name.endswith(".csv"):
        return None
    day = name[len("mt5_ticks_"):-len(".csv")]
    if len(day) == 8 and day.isdigit():
        try:
            datetime.strptime(day, "%Y%m%d")
        except ValueError:
            return None
        return day
    return None


def _shift_day(day: str, delta_days: int) -> str | None:
    """``YYYYMMDD`` shifted by ``delta_days`` (negative = earlier)."""
    try:
        d = datetime.strptime(day, "%Y%m%d").date()
    except ValueError:
        return None
    from datetime import timedelta
    return (d + timedelta(days=delta_days)).strftime("%Y%m%d")


def tick_csv_name(day: str) -> str:
    """File name for one UTC day (``day`` = ``YYYYMMDD``)."""
    return f"mt5_ticks_{day}.csv"


def _tick_ts_key(ts, ts_txt: str):
    """Comparable UTC instant for a tick timestamp, or None when
    it cannot be parsed (the row is still logged as seen; its
    order simply cannot be judged, so the guards skip it)."""
    try:
        if isinstance(ts, datetime):
            dt = ts
        else:
            dt = datetime.fromisoformat(
                str(ts_txt).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


class TickLogger:
    """Append every processed tick to its UTC-day CSV.

    One open handle per day, rotated on date change, flushed per
    write.  Logging never raises into the tick loop — callers wrap
    in try/except and the logger itself guards the write.

    Integrity (see the module docstring): rows are labeled with
    the logger's ``symbol``; foreign-symbol ticks, out-of-order
    ticks and divergent same-timestamp prints are refused and
    counted (``dropped_foreign`` / ``dropped_out_of_order`` /
    ``dropped_divergent``).  Per-day tail state (last timestamp +
    bid, and the file's own column layout) is seeded from the
    existing file on first open, so the guards hold across
    restarts and on legacy-shaped files.

    Retention: the warehouse is BOUNDED, not append-forever.  The
    runner calls :meth:`prune` on UTC day rollover and at startup
    (never implicitly here, so the runner's open-position guard is
    always applied): the newest ``retain_days`` days are kept
    (today included), except today's file and every file from
    ``keep_since_day`` onward (the earliest open position's open
    day — a live position's ticks are never evicted while it is
    open).
    """

    def __init__(self, directory: str | Path, *,
                 symbol: str = "",
                 retain_days: int = TICK_CSV_RETAIN_DAYS):
        self.directory = Path(directory)
        self._disabled = False
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            # A file where the dir must be killed startup; the
            # logger degrades to refusing every row, named by
            # rows staying 0 — never raises into the loop.
            self._disabled = True
        self.symbol = str(symbol or "").strip()
        # retain_days=0 is explicit (today only, pinned);
        # negative/junk crashed init or wiped by guess.
        self.retain_days = retain_days if isinstance(
            retain_days, int) and not isinstance(retain_days, bool) \
            and 0 <= retain_days <= 3650 else TICK_CSV_RETAIN_DAYS
        self._day: str | None = None
        self._fh = None
        self._writer = None
        self.rows = 0
        self.dropped_foreign = 0
        self.dropped_out_of_order = 0
        self.dropped_divergent = 0
        self.dropped_future = 0
        self.dropped_corrupt = 0
        # Per-day write state, seeded from the file on first open:
        # {"cols": the file's column layout, "key": last written
        # timestamp (aware datetime) or None, "bid": its bid}.
        self._tails: dict[str, dict] = {}

    def _seed_tail(self, day: str, path: Path) -> dict:
        """Read an existing day file's layout + last row so the
        guards continue seamlessly across a restart.  An unreadable
        or empty file starts fresh with the current layout."""
        tail = {"cols": TICK_CSV_COLUMNS, "key": None, "bid": None,
                "blocked": False}
        try:
            if path.exists() and path.stat().st_size > 0:
                # Bounded tail read: a full tick day is hundreds
                # of MB; read_text() of the whole file on restart
                # was an OOM/slow-start trap.  Header from the
                # first line, last row from the last chunk.
                with path.open("rb") as fh:
                    head = fh.readline(65536).decode(
                        "utf-8", "replace")
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(max(0, size - 65536))
                    chunk = fh.read().decode("utf-8", "replace")
                header = tuple(next(csv.reader(
                    io.StringIO(head)), []))
                if header in (TICK_CSV_COLUMNS,
                              LEGACY_TICK_CSV_COLUMNS):
                    tail["cols"] = header
                elif head.strip():
                    # Unknown layout: appending current-shape
                    # rows under a foreign header corrupts both.
                    tail["blocked"] = True
                if chunk and not chunk.endswith(("\n", "\r")):
                    # Crash-torn final row: appending merged the
                    # next tick into it, corrupting both.  Drop
                    # the partial tail line from seeding and
                    # truncate it from the file.
                    cut = chunk.rfind("\n")
                    keep = chunk[:cut + 1] if cut >= 0 else ""
                    try:
                        with path.open("r+b") as fh:
                            fh.truncate(size - len(chunk.encode(
                                "utf-8", "replace"))
                                + len(keep.encode("utf-8",
                                                   "replace")))
                    except OSError:
                        tail["blocked"] = True
                    chunk = keep
                lines = [ln for ln in chunk.splitlines() if ln.strip()]
                if len(lines) > 1 or (lines and size > len(head)):
                    last = dict(zip(tail["cols"], next(csv.reader(
                        io.StringIO(lines[-1])), [])))
                    tail["key"] = _tick_ts_key(
                        None, last.get("time", ""))
                    try:
                        bid = float(last.get("bid", ""))
                        tail["bid"] = bid if math.isfinite(bid) \
                            and bid > 0 else None
                    except (TypeError, ValueError):
                        tail["bid"] = None
        except OSError:
            pass
        self._tails[day] = tail
        return tail

    def _open_day(self, day: str) -> None:
        if self._day == day and self._fh is not None \
                and not self._fh.closed:
            return
        self.close()
        path = self.directory / tick_csv_name(day)
        if day not in self._tails:
            self._seed_tail(day, path)
        new_file = not path.exists() or path.stat().st_size == 0
        self._fh = path.open("a", newline="", encoding="utf-8", errors="replace")
        self._writer = csv.writer(self._fh)
        if new_file:
            self._writer.writerow(TICK_CSV_COLUMNS)
            self._tails[day]["cols"] = TICK_CSV_COLUMNS
        self._day = day

    def log(self, tick: dict) -> bool:
        """Append one tick dict.  Returns False (never raises) on
        bad input or an integrity refusal (foreign symbol,
        out-of-order, divergent duplicate — each counted)."""
        try:
            if self._disabled or not isinstance(tick, dict):
                return False
            ts = tick.get("time")
            if ts is None:
                return False
            # Parse the stamp FIRST: a junk string minted a
            # junk day file (20261340), a naive datetime was
            # read in LOCAL time for the day but UTC for the
            # order key, and a future print poisoned the tail
            # so every real tick after it dropped out-of-order.
            if isinstance(ts, datetime):
                key0 = ts if ts.tzinfo is not None else \
                    ts.replace(tzinfo=timezone.utc)
                key0 = key0.astimezone(timezone.utc)
            else:
                key0 = _tick_ts_key(None, str(ts))
                if key0 is None:
                    self.dropped_corrupt += 1
                    return False
            if key0 > datetime.now(timezone.utc) \
                    + timedelta(seconds=60):
                self.dropped_future += 1
                return False
            day = key0.strftime("%Y%m%d")
            ts_txt = key0.isoformat()

            def _num(name, default=None):
                v = tick.get(name, default)
                if isinstance(v, bool) or not isinstance(
                        v, (int, float)) \
                        or not math.isfinite(float(v)):
                    return None
                return float(v)
            bid, ask = _num("bid"), _num("ask")
            if bid is None or ask is None or bid <= 0 or ask < bid:
                # NaN/inf/inverted prints were written verbatim
                # into the warehouse.
                self.dropped_corrupt += 1
                return False
            spread = _num("spread", ask - bid)
            if spread is None or spread < 0:
                spread = ask - bid
            tick_symbol = tick.get("symbol")
            if self.symbol and tick_symbol \
                    and str(tick_symbol) != self.symbol:
                self.dropped_foreign += 1
                return False
            self._open_day(day)
            assert self._writer is not None
            tail = self._tails[day]
            if tail.get("blocked"):
                self.dropped_corrupt += 1
                return False
            key = _tick_ts_key(ts, ts_txt)
            if key is not None and tail["key"] is not None:
                if key < tail["key"]:
                    self.dropped_out_of_order += 1
                    return False
                if key == tail["key"] and tail["bid"] is not None:
                    # Anchor to FIRST bid at this stamp: bound
                    # vs previous print ratcheted +$9 steps.
                    anchor = tail.get("anchor_bid") or tail["bid"]
                    bound = max(
                        DIVERGENT_DUPLICATE_FLOOR,
                        DIVERGENT_DUPLICATE_FRACTION
                        * abs(anchor))
                    if abs(bid - anchor) > bound:
                        self.dropped_divergent += 1
                        return False
            def _vol(name):
                v = _num(name, 0)
                if v is None or v < 0:
                    return 0
                return int(v) if float(v).is_integer() else v
            values = {
                "symbol": self.symbol,
                "time": ts_txt,
                "bid": f"{bid:.5f}",
                "ask": f"{ask:.5f}",
                "tick_volume": _vol("tick_volume"),
                "real_volume": _vol("real_volume"),
                "spread": f"{spread:.5f}",
            }
            try:
                self._writer.writerow(
                    [values.get(col, "") for col in tail["cols"]])
                self._fh.flush()
            except Exception:
                # A dead handle (disk full / closed under us)
                # failed every later tick forever; reset so the
                # next tick reopens.
                self.close()
                raise
            if key is not None:
                if tail.get("key") != key:
                    tail["anchor_bid"] = bid
                tail["key"] = key
                tail["bid"] = bid
            self.rows += 1
            return True
        except Exception:
            return False

    def log_many(self, ticks: Iterable[dict]) -> int:
        """Log an iterable of ticks; returns rows written."""
        try:
            return sum(1 for t in ticks if self.log(t))
        except TypeError:
            return 0

    def prune(self, *, keep_since_day: str | None = None,
              today: str | None = None) -> list[str]:
        """Delete tick-CSV day files older than retention.

        Keeps: today's file (always — the live record, and the
        currently open handle), every file from ``keep_since_day``
        onward (a live position's open day onward), and the newest
        ``retain_days`` days (today included) otherwise.  A malformed
        ``keep_since_day`` skips pruning entirely (fail-closed:
        never evict on a guessed span).  Never raises; returns the
        deleted filenames for journaling.  Non-tick files are never
        touched.
        """
        try:
            if self._disabled:
                return []
            retain = self.retain_days if isinstance(
                self.retain_days, int) and not isinstance(
                self.retain_days, bool) \
                and 0 <= self.retain_days <= 3650 \
                else TICK_CSV_RETAIN_DAYS
            if today is None:
                today = datetime.now(timezone.utc).strftime("%Y%m%d")
            if tick_csv_day(f"mt5_ticks_{today}.csv") is None:
                return []
            if keep_since_day is not None and \
                    tick_csv_day(f"mt5_ticks_{keep_since_day}.csv") \
                    is None:
                return []
            cutoff = _shift_day(today, -(retain - 1))
            if cutoff is None:
                return []
            protected = {today}
            if self._day is not None:
                protected.add(self._day)
            deleted = []
            for path in sorted(self.directory.glob("mt5_ticks_*.csv")):
                day = tick_csv_day(path.name)
                if day is None or day in protected:
                    continue
                # Either protection keeps the file: within
                # retention, or at/after the earliest open
                # position's day.  keep_since_day only ever
                # EXTENDS retention backward, never shrinks it.
                if day >= cutoff:
                    continue
                if keep_since_day is not None \
                        and day >= keep_since_day:
                    continue
                try:
                    path.unlink()
                except OSError:
                    continue
                deleted.append(path.name)
            return deleted
        except Exception:
            return []

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:  # noqa: BLE001,S110 - teardown total
                pass
        self._fh = None
        self._writer = None
        self._day = None


def normalize_tick_frame(df, symbol: str = ""):
    """Terminal tick frame -> the canonical CSV columns.

    ``copy_ticks_range`` rows carry ``time, bid, ask, volume, flags``
    (and ``volume_real`` when the terminal reports it).  ``volume``
    is tick volume; ``spread`` is recomputed as ask - bid.  Every
    row is labeled with ``symbol`` (the feed's own symbol when the
    caller passes it) — the same labeled shape the live warehouse
    writes.
    """
    import pandas as pd

    if not isinstance(df, pd.DataFrame) or len(df) == 0 \
            or not {"time", "bid", "ask"} <= set(df.columns):
        return pd.DataFrame(columns=list(TICK_CSV_COLUMNS))
    work = df.copy()
    for col in ("bid", "ask", "volume", "volume_real"):
        if col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce")
    times = pd.to_datetime(work["time"], utc=True, errors="coerce")
    ok = times.notna() & (work["bid"] > 0) \
        & (work["ask"] >= work["bid"]) \
        & (work["bid"].abs() != float("inf")) \
        & (work["ask"].abs() != float("inf"))
    work = work[ok]
    times = times[ok]
    order = times.argsort(kind="stable")
    work = work.iloc[order]
    times = times.iloc[order]
    out = pd.DataFrame(index=range(len(work)))
    out["time"] = times.dt.strftime(
        "%Y-%m-%dT%H:%M:%S.%f+00:00").to_numpy()
    out["bid"] = work["bid"].to_numpy(dtype=float)
    out["ask"] = work["ask"].to_numpy(dtype=float)

    def _vol(col):
        if col not in work.columns:
            return 0
        v = work[col].to_numpy(dtype=float)
        bad = ~pd.Series(v).map(
            lambda x: bool(math.isfinite(x) and x >= 0)
        ).to_numpy(dtype=bool)
        v = v.copy()
        v[bad] = 0
        return v
    out["tick_volume"] = _vol("volume")
    out["real_volume"] = _vol("volume_real")
    out["spread"] = out["ask"] - out["bid"]
    # Assigned last, once the frame's index exists: a scalar
    # assigned to an empty frame creates a zero-length column
    # that the Series assignments then NaN out.
    out["symbol"] = str(symbol or "")
    return out[list(TICK_CSV_COLUMNS)]


def export_tick_history(feed, start: datetime, end: datetime,
                        out_path: str | Path) -> tuple[Path, int]:
    """Pull terminal tick history into one CSV. Returns (path, rows)."""
    if not isinstance(start, datetime) \
            or not isinstance(end, datetime) or end <= start:
        raise ValueError("export_tick_history needs start < end")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df = feed.ticks_range(start, end)
    symbol = getattr(getattr(feed, "cfg", None), "symbol", "") \
        or getattr(feed, "symbol", "") or ""
    norm = normalize_tick_frame(df, symbol=symbol)
    # Atomic: a failed export never truncates the prior file.
    tmp = out_path.with_suffix(out_path.suffix + f".{os.getpid()}.tmp")
    norm.to_csv(tmp, index=False)
    os.replace(tmp, out_path)
    return out_path, len(norm)
