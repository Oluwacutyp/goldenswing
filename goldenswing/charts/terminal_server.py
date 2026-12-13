"""Interactive terminal server: the engine serves its own live view.

Stdlib only (``http.server.ThreadingHTTPServer``) — no new dependency
for a read-only page. The server is transport only: every fact comes
from the provider (the runner's live stack + latest-signal studies +
calendar read). The server never decides, never orders, never holds
market state of its own.

Routes (GET only — read-only is enforced, not promised):

- ``GET /`` — the terminal page (``charts.terminal``).
- ``GET /api/frames?tf=M5`` — capped bars + session spans + studies
  as data for one timeframe. ``&before=ISO`` returns the bars up
  to that time (historical navigation); the structure payload is
  always measured on the returned bars, so a historical view shows
  only what was knowable then. The payload also carries the
  workspace structure (swings, breaks, liquidity sweeps, FVGs,
  named session levels, session range, volatility regime, the
  expected path to the session target) and a ``missing`` list for
  anything that could not be measured.
  ``&overlays=`` selects which structure groups ride along:
  comma-separated names, or ``all`` for the full measured
  structure. With no ``overlays`` the payload carries only the
  clean default — session levels, session range, expected path —
  the owner's reference set (clean chart: candles, named levels,
  Friday range band, one path to the target, nothing else).
  Unknown names answer 400.
- ``GET /evidence`` — the per-playbook evidence map +
  census vote/recorded-only states (``charts.evidence_surface``).
- ``GET /api/mtf`` — each timeframe's measured state, from its own
  bars: trend from its own swings, volatility regime from its own
  ATR, range position from its own prior session range.
- ``GET /api/status`` — server time, market-open per the engine
  calendar, and per-timeframe last-bar age + stale flags.
- ``GET /api/divergences`` — active broker/journal divergences from
  the real journal (only when the provider wires the hook; else
  404). Empty list means none — the page shows no banner.
- ``POST /api/divergences/resolve`` — clear one divergence with
  provenance + idempotency (``live.divergence_api``), token-auth'd,
  only when the provider wires the hook; else 405. This is the one
  write the terminal allows: it appends a clearance record to the
  journal. It cannot place, modify, or close an order.

Anything else: POST/PUT/DELETE/PATCH answer 405, unknown paths 404,
unknown timeframes 400. There is no order or command endpoint
anywhere in this module — a client cannot trade through it. A
provider without the divergence hook keeps the terminal fully
read-only, exactly as before.

Provider protocol (duck-typed, implemented by the runner):

- ``frames(tf)`` -> frame with a DatetimeIndex and OHLC columns,
  or None when the stack has no bars for that timeframe.
- ``studies()`` -> dict (``signal``, ``signal_time``, ``zone``,
  ``nearby``, ``fib``) from the latest signal, or None when no
  signal has been charted yet.
- ``status()`` -> dict (``server_time`` ISO, ``market_open`` bool,
  ``tfs`` mapping tf -> ``last_bar`` ISO or None).
- Optional ``divergences()`` -> list of active-divergence rows and
  ``divergence_resolve(headers, body)`` -> (http_status, dict):
  the divergence dashboard hook (the runner wires both; absent =
  read-only terminal, resolve answers 405).

Freshness rule (mirrors /status semantics): a timeframe is stale
iff the market is open AND its last closed bar is older than twice
its interval. Market closed reads CLOSED, never stale — closed is
not a breach.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlparse

from ..reader import session_timeframes as sessions
from .safe_json import clean_bar_rows, dumps_strict
from .structure import measure_workspace, mtf_state
from .terminal import build_terminal_page

TF_INTERVALS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
                "H1": 3600, "H4": 14400, "D1": 86400}
TF_ORDER = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")
_BARS_CAP = 500

# The clean default (owner correction 2026-11-23): the reference
# chart shows candles, named session levels, the Friday range band
# and the expected path — nothing else. Every other group stays
# measurable and available behind its toggle; the default payload
# simply does not carry it until asked for.
DEFAULT_OVERLAYS = ("session_levels", "session_range", "expected_path")
ALL_OVERLAYS = ("session_levels", "session_range", "expected_path",
                "swings", "breaks", "liquidity", "fvgs", "volatility")


def filter_structure(structure: dict, overlays) -> dict:
    """Return the structure payload carrying only `overlays` groups.

    Unrequested list groups come back empty; the session range
    reads ``{"prior": None, "current": None}``, the volatility
    block reads ``{"regime": "unknown"}``, the expected path reads
    None. ``as_of``, ``bars`` and ``missing`` are measurement
    facts, never filtered — a group that could not be measured
    still says so.
    """
    wanted = set(overlays)
    out = dict(structure)
    for key in ("swings", "breaks", "liquidity", "fvgs",
                "session_levels"):
        if key not in wanted:
            out[key] = []
    if "session_range" not in wanted:
        out["session_range"] = {"prior": None, "current": None}
    if "volatility" not in wanted:
        out["volatility"] = {"regime": "unknown"}
    if "expected_path" not in wanted:
        out["expected_path"] = None
    return out


def bars_to_rows(frame) -> list:
    """Frame -> [iso, open, high, low, close] rows, newest capped.

    A sixth element (volume) rides along when the frame carries
    a volume column; rows stay five elements otherwise.
    """
    vol_col = next((c for c in ("tick_volume", "volume",
                                "real_volume") if c in frame), None)
    rows = []
    for ts, row in frame.iloc[-_BARS_CAP:].iterrows():
        try:
            iso = ts.isoformat() if hasattr(ts, "isoformat") else str(ts)
            out = [iso, float(row["open"]), float(row["high"]),
                   float(row["low"]), float(row["close"])]
            if vol_col is not None:
                out.append(float(row[vol_col]))
            rows.append(out)
        except Exception:
            continue
    return clean_bar_rows(rows)


def session_spans(frame) -> list:
    """Killzone runs over the capped window, as [start_i, end_i]."""
    view = frame.iloc[-_BARS_CAP:]
    spans = []
    run_start = None
    n = len(view)
    for i, ts in enumerate(view.index):
        try:
            _name, kz = sessions.session_of(ts)
        except Exception:
            kz = None
        if kz and run_start is None:
            run_start = i
        if (not kz or i == n - 1) and run_start is not None:
            run_end = i if not kz else i + 1
            spans.append([run_start, run_end])
            run_start = None
    return spans


def _parse_iso(value: str | None):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def compute_status(*, server_time: str, market_open: bool,
                   last_bars: dict, now: datetime | None = None) -> dict:
    """Freshness payload: per-TF last bar, age, and stale flag."""
    now = now or datetime.now(timezone.utc)
    tfs = {}
    for tf in TF_ORDER:
        last = last_bars.get(tf)
        last_dt = _parse_iso(last)
        age = (now - last_dt).total_seconds() if last_dt else None
        stale = bool(market_open and age is not None
                     and age > 2 * TF_INTERVALS[tf])
        tfs[tf] = {"last_bar": last, "age_s": age, "stale": stale}
    return {"server_time": server_time, "market_open": market_open,
            "tfs": tfs}


def make_handler(provider, instrument: str):
    """Build the request handler class bound to one provider."""

    class TerminalHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep the engine log clean
            pass

        def _send_json(self, code: int, payload: dict) -> None:
            body = dumps_strict(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, code: int, body: str) -> None:
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802 - stdlib handler name
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/":
                self._send_html(200, build_terminal_page(
                    instrument=instrument))
                return
            if path == "/evidence":
                # Evidence map on the live terminal (wiring lane
                # 2026-12-12): before this route the map was
                # reachable only through the export-built signal
                # web page, never from the running engine.
                try:
                    from .evidence_surface import (
                        evidence_surface_model,
                        render_evidence_section,
                    )
                    body = render_evidence_section(
                        evidence_surface_model())
                    page = (
                        "<!DOCTYPE html><html><head><meta "
                        "charset='utf-8'><title>GoldenSwing "
                        "evidence</title></head><body>"
                        "<h1>GoldenSwing — evidence map</h1>"
                        + body + "</body></html>")
                    self._send_html(200, page)
                except Exception as exc:  # noqa: BLE001
                    self._send_json(
                        500, {"error": f"evidence: {exc}"})
                return
            if path == "/api/frames":
                tf = (parse_qs(parsed.query).get("tf") or [None])[0]
                if tf is None:
                    self._send_json(400, {"error": "tf is required"})
                    return
                if tf not in TF_INTERVALS:
                    self._send_json(400, {"error": f"unknown tf {tf!r}"})
                    return
                before_raw = (parse_qs(parsed.query).get("before")
                              or [None])[0]
                before = None
                if before_raw is not None:
                    before = _parse_iso(before_raw)
                    if before is None:
                        self._send_json(
                            400, {"error": f"bad before {before_raw!r}"})
                        return
                overlays_raw = (parse_qs(parsed.query).get("overlays")
                                or [None])[0]
                if overlays_raw is None:
                    overlays = set(DEFAULT_OVERLAYS)
                elif overlays_raw.strip().lower() == "all":
                    overlays = set(ALL_OVERLAYS)
                else:
                    overlays = {o.strip() for o in
                                overlays_raw.split(",") if o.strip()}
                    unknown = overlays - set(ALL_OVERLAYS)
                    if unknown:
                        self._send_json(
                            400, {"error": "unknown overlays "
                                           f"{sorted(unknown)!r}"})
                        return
                try:
                    frame = provider.frames(tf)
                except Exception as exc:
                    self._send_json(500, {"error": f"provider: {exc}"})
                    return
                if frame is None or len(frame) == 0:
                    self._send_json(404, {"error": f"no bars for {tf}"})
                    return
                if before is not None:
                    try:
                        frame = frame.loc[frame.index <= before]
                    except Exception as exc:
                        self._send_json(
                            500, {"error": f"before slice: {exc}"})
                        return
                    if len(frame) == 0:
                        self._send_json(
                            404, {"error": f"no bars for {tf} "
                                          f"before {before_raw}"})
                        return
                # One cap for every consumer: bars, session spans
                # and the structure payload must share bar
                # coordinates.  Measuring the structure on the
                # provider's full frame while the page only receives
                # the last 500 bars left every bar-indexed overlay
                # (swings, breaks, sweeps, FVGs, vol run, expected
                # path) outside the drawn window, so none of them
                # ever rendered — the levels (price-based) were the
                # only overlays that showed.
                frame = frame.iloc[-_BARS_CAP:]
                try:
                    studies = provider.studies()
                except Exception:
                    studies = None
                try:
                    structure = measure_workspace(frame)
                except Exception as exc:
                    structure = {"as_of": None, "bars": len(frame),
                                 "swings": [], "breaks": [],
                                 "liquidity": [], "fvgs": [],
                                 "session_levels": [],
                                 "session_range": {"prior": None,
                                                   "current": None},
                                 "volatility": {"regime": "unknown"},
                                 "expected_path": None,
                                 "missing": [{"what": "structure",
                                              "reason": str(exc)}]}
                structure = filter_structure(structure, overlays)
                self._send_json(200, {
                    "tf": tf, "bars": bars_to_rows(frame),
                    "sessions": session_spans(frame),
                    "studies": studies, "structure": structure,
                    "before": before_raw})
                return
            if path == "/api/mtf":
                states = {}
                for tf in TF_ORDER:
                    try:
                        frame = provider.frames(tf)
                    except Exception as exc:
                        states[tf] = {"tf": tf, "available": False,
                                      "reason": f"provider: {exc}"}
                        continue
                    if frame is None or len(frame) == 0:
                        states[tf] = {"tf": tf, "available": False,
                                      "reason": "no bars"}
                        continue
                    try:
                        states[tf] = mtf_state(frame, tf=tf)
                    except Exception as exc:
                        states[tf] = {"tf": tf, "available": False,
                                      "reason": str(exc)}
                self._send_json(200, {"tfs": states})
                return
            if path == "/api/status":
                try:
                    raw = provider.status()
                except Exception as exc:
                    self._send_json(500, {"error": f"provider: {exc}"})
                    return
                payload = compute_status(
                    server_time=raw.get("server_time", ""),
                    market_open=bool(raw.get("market_open", False)),
                    last_bars={tf: (raw.get("tfs") or {}).get(tf)
                               for tf in TF_ORDER})
                payload["instrument"] = instrument
                self._send_json(200, payload)
                return
            if path == "/api/divergences":
                hook = getattr(provider, "divergences", None)
                if not callable(hook):
                    self._send_json(
                        404, {"error": "divergences not wired"})
                    return
                try:
                    rows = hook() or []
                except Exception as exc:  # noqa: BLE001 — provider read
                    self._send_json(500, {"error": f"provider: {exc}"})
                    return
                self._send_json(200, {"divergences": list(rows)})
                return
            self._send_json(404, {"error": "unknown path"})

        def do_POST(self):  # noqa: N802 - stdlib handler name
            # The one write: divergence clearance, and only when the
            # provider wired the hook. Everything else stays 405 —
            # the read-only boundary is the default, not a promise.
            path = urlparse(self.path).path
            hook = getattr(provider, "divergence_resolve", None)
            if path != "/api/divergences/resolve" \
                    or not callable(hook):
                self._method_not_allowed()
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > 65536:
                self._send_json(400, {"status": "error",
                                      "error": "bad body length"})
                return
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"status": "error",
                                      "error": "body must be JSON"})
                return
            headers = {k: v for k, v in self.headers.items()}
            try:
                code, payload = hook(headers, body)
            except Exception:  # noqa: BLE001 — never leak internals
                self._send_json(500, {"status": "error",
                                      "error": "internal error"})
                return
            self._send_json(int(code), dict(payload))

        def _method_not_allowed(self) -> None:
            self._send_json(405, {"error": "terminal is read-only"})

        do_PUT = _method_not_allowed  # noqa: N802
        do_DELETE = _method_not_allowed  # noqa: N802
        do_PATCH = _method_not_allowed  # noqa: N802

    return TerminalHandler


class TerminalServer:
    """A terminal server bound to one provider, localhost-first."""

    def __init__(self, provider, *, host: str = "127.0.0.1",
                 port: int = 8899, instrument: str = "XAUUSD"):
        self._httpd = ThreadingHTTPServer(
            (host, port), make_handler(provider, instrument))
        self._httpd.daemon_threads = True
        self.host = host
        self.port = self._httpd.server_address[1]
        self._thread: Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> str:
        """Start serving in a daemon thread; idempotent."""
        if self.running:
            return self.url
        self._thread = Thread(target=self._httpd.serve_forever,
                              kwargs={"poll_interval": 0.25},
                              daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        """Stop serving; safe to call when never started."""
        if self._thread is None:
            return
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread = None
