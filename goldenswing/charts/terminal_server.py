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
import math
import numbers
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


def _finite_num(value):
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _clean_studies(raw):
    """Provider studies -> drawable shape or None.

    Junk studies (nearby a string, fib levels a string, zone a
    string) crashed the page's draw loop and blanked the whole
    terminal; each piece degrades to its named absence instead.
    """
    if not isinstance(raw, dict):
        return None
    out = {"signal": raw.get("signal")[:128]
           if isinstance(raw.get("signal"), str) else None,
           "signal_time": raw.get("signal_time")[:64]
           if isinstance(raw.get("signal_time"), str) else None,
           "zone": None, "nearby": [], "fib": None}
    zone = raw.get("zone")
    if isinstance(zone, dict):
        top, bottom = _finite_num(zone.get("top")), \
            _finite_num(zone.get("bottom"))
        if top is not None and bottom is not None and top >= bottom:
            out["zone"] = {"top": top, "bottom": bottom}
    nearby = raw.get("nearby")
    if isinstance(nearby, (list, tuple)):
        for z in nearby[:50]:
            if not isinstance(z, dict):
                continue
            level = _finite_num(z.get("level"))
            if level is None:
                continue
            out["nearby"].append({
                "level": level,
                "side": z.get("side")[:32]
                if isinstance(z.get("side"), str) else "",
                "tier": z.get("tier")[:32]
                if isinstance(z.get("tier"), str) else ""})
    fib = raw.get("fib")
    if isinstance(fib, dict):
        levels = []
        raw_levels = fib.get("levels")
        if isinstance(raw_levels, (list, tuple)):
            for item in raw_levels[:20]:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    frac, price = _finite_num(item[0]), \
                        _finite_num(item[1])
                    if frac is not None and price is not None:
                        levels.append([frac, price])
        def _pair(v):
            if isinstance(v, (list, tuple)) and len(v) >= 2:
                lo, hi = _finite_num(v[0]), _finite_num(v[1])
                if lo is not None and hi is not None and hi >= lo:
                    return [lo, hi]
            return None
        out["fib"] = {"levels": levels,
                      "range": _pair(fib.get("range")),
                      "ote": _pair(fib.get("ote"))}
    return out


def filter_structure(structure, overlays) -> dict:
    """Return the structure payload carrying only `overlays` groups.

    Unrequested list groups come back empty; the session range
    reads ``{"prior": None, "current": None}``, the volatility
    block reads ``{"regime": "unknown"}``, the expected path reads
    None. ``as_of``, ``bars`` and ``missing`` are measurement
    facts, never filtered — a group that could not be measured
    still says so. Junk group shapes degrade to empty/None: the
    page iterates these, and one string group blanked it.
    """
    wanted = set(overlays or ()) if isinstance(
        overlays, (list, tuple, set, frozenset)) else set()
    out = dict(structure) if isinstance(structure, dict) else {}
    for key in ("swings", "breaks", "liquidity", "fvgs",
                "session_levels"):
        group = out.get(key)
        out[key] = [g for g in group[:1000] if isinstance(g, dict)] \
            if isinstance(group, (list, tuple)) and key in wanted \
            else []
    rng = out.get("session_range")
    if "session_range" in wanted and isinstance(rng, dict):
        out["session_range"] = {
            k: rng.get(k) if isinstance(rng.get(k), dict) else None
            for k in ("prior", "current")}
    else:
        out["session_range"] = {"prior": None, "current": None}
    vol = out.get("volatility")
    out["volatility"] = vol if "volatility" in wanted \
        and isinstance(vol, dict) else {"regime": "unknown"}
    path = out.get("expected_path")
    out["expected_path"] = path if "expected_path" in wanted \
        and isinstance(path, dict) else None
    missing = out.get("missing")
    out["missing"] = [m for m in missing[:50]
                      if isinstance(m, dict)] \
        if isinstance(missing, (list, tuple)) else []
    return out


def _clean_positions(view) -> list:
    """Positions of the bars that survive cleaning, in drawn
    order: possible finite OHLC, deduped by timestamp (last
    read wins), ascending. Bars, session spans and structure
    indices must share THESE coordinates — measuring spans /
    structure on the raw frame while the page draws cleaned
    bars shifted every overlay off its bar."""
    try:
        if not {"open", "high", "low", "close"} <= set(view.columns):
            return []
    except Exception:  # noqa: BLE001
        return []
    by_key = {}
    for pos, (ts, row) in enumerate(view.iterrows()):
        try:
            iso = ts.isoformat() if hasattr(ts, "isoformat") else str(ts)
            ohlc = [_finite_num(row[k]) for k in
                    ("open", "high", "low", "close")]
        except Exception:  # noqa: BLE001, S112
            continue
        if _parse_iso(iso) is None or any(
                v is None or v <= 0 for v in ohlc) \
                or ohlc[1] < max(ohlc[0], ohlc[3]) \
                or ohlc[2] > min(ohlc[0], ohlc[3]):
            continue
        by_key[iso] = pos
    return [by_key[k] for k in sorted(by_key)]


def _cleaned_view(frame):
    """The capped frame reduced to its drawn bars, or None."""
    if frame is None or not hasattr(frame, "iloc") \
            or not hasattr(frame, "columns"):
        return None
    try:
        view = frame.iloc[-_BARS_CAP:]
        positions = _clean_positions(view)
        return view.iloc[positions] if positions else None
    except Exception:  # noqa: BLE001
        return None


def bars_to_rows(frame) -> list:
    """Frame -> [iso, open, high, low, close] rows, newest capped.

    A sixth element (volume) rides along when the frame carries
    a volume column; rows stay five elements otherwise.
    """
    view = _cleaned_view(frame)
    if view is None:
        return []
    vol_col = next((c for c in ("tick_volume", "volume",
                                "real_volume") if c in view), None)
    rows = []
    for ts, row in view.iterrows():
        try:
            iso = ts.isoformat() if hasattr(ts, "isoformat") else str(ts)
            out = [iso, float(row["open"]), float(row["high"]),
                   float(row["low"]), float(row["close"])]
            if vol_col is not None:
                vol = _finite_num(row[vol_col])
                out.append(vol if vol is not None and vol > 0 else None)
            rows.append(out)
        except Exception:  # noqa: BLE001, S112
            continue
    return clean_bar_rows(rows)


def session_spans(frame) -> list:
    """Killzone runs over the cleaned capped window, as
    [start_i, end_i] in drawn-bar coordinates."""
    view = _cleaned_view(frame)
    if view is None:
        return []
    spans = []
    run_start = None
    n = len(view)
    for i, ts in enumerate(view.index):
        try:
            _name, kz = sessions.session_of(ts)
        except Exception:  # noqa: BLE001
            kz = None
        if kz and run_start is None:
            run_start = i
        if (not kz or i == n - 1) and run_start is not None:
            run_end = i if not kz else i + 1
            spans.append([run_start, run_end])
            run_start = None
    return spans


def _parse_iso(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def compute_status(*, server_time: str, market_open: bool,
                   last_bars: dict, now: datetime | None = None) -> dict:
    """Freshness payload: per-TF last bar, age, and stale flag."""
    if not isinstance(now, datetime):
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    # Exactly True is open: bool("false") read a closed market open.
    market_open = market_open is True
    if not isinstance(last_bars, dict):
        last_bars = {}
    tfs = {}
    for tf in TF_ORDER:
        last = last_bars.get(tf)
        if not isinstance(last, str):
            last = None
        last_dt = _parse_iso(last)
        age = (now - last_dt).total_seconds() if last_dt else None
        if age is not None and age < 0:
            # Future-stamped bar: corrupt timing, not a live feed.
            age, last = None, None
        if last_dt is None:
            last = None  # garbage/missing stamp is named unknown
        # Unknown age while open IS stale: it rendered LIVE 0s
        # (Math.round(null)) — a feed with no readable last bar
        # must never read live. Closed stays not-stale.
        stale = bool(market_open and (age is None
                                      or age > 2 * TF_INTERVALS[tf]))
        tfs[tf] = {"last_bar": last, "age_s": age, "stale": stale}
    return {"server_time": server_time, "market_open": market_open,
            "tfs": tfs}


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_WILDCARD_HOSTS = {"0.0.0.0", "::", "*"}
_SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
    ("Content-Security-Policy",
     ("default-src 'self'; script-src 'unsafe-inline'; "
      "style-src 'unsafe-inline'; img-src 'self' data:; "
      "connect-src 'self'; frame-ancestors 'none'; "
      "base-uri 'none'; form-action 'self'")),
)


def _host_allowed(host_header, bound_host: str) -> bool:
    """DNS-rebinding guard.

    Bound to loopback, a browser tricked by a rebinding domain
    still sends that domain in Host — refuse anything that is
    not a loopback name (or the bound host). A wildcard bind is
    the owner's explicit LAN exposure; Host cannot protect it.
    A missing Host (HTTP/1.0 local tools) is allowed: browsers
    always send one, so its absence is not the attack shape.
    The parse is strict: userinfo shapes ("[::1]@evil.com",
    "127.0.0.1:8899@evil.com" — the bracket/colon split used to
    read those as loopback), junk ports and path/space smuggles
    are refused outright.
    """
    if not isinstance(bound_host, str):
        return False
    if bound_host in _WILDCARD_HOSTS:
        return True
    if host_header is None or not str(host_header).strip():
        return True
    host = str(host_header).strip().lower()
    if any(c in host for c in "@ /\\\t\r\n") or not host:
        return False
    if host.startswith("["):  # [::1] or [::1]:8899, nothing else
        close = host.find("]")
        if close < 0:
            return False
        rest = host[close + 1:]
        if rest and not (rest.startswith(":")
                         and rest[1:].isdigit()
                         and int(rest[1:]) <= 65535):
            return False
        host = host[1:close]
    elif host.count(":") == 1:
        host, _, port = host.partition(":")
        if not port.isdigit() or int(port) > 65535:
            return False
    elif host.count(":") > 1 and host != "::1":
        return False
    return host in _LOOPBACK_HOSTS or host == bound_host.lower()


def make_handler(provider, instrument: str, bound_host: str = "127.0.0.1"):
    """Build the request handler class bound to one provider."""

    class TerminalHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "GoldenSwing"
        sys_version = ""
        # A stalled client must not pin a thread forever.
        timeout = 10

        def log_message(self, *args):  # keep the engine log clean
            pass

        def _guard(self) -> bool:
            """Host + size gate shared by every method."""
            if len(self.path or "") > 8192:
                self.close_connection = True
                self._send_json(414, {"error": "path too long"})
                return False
            if not _host_allowed(self.headers.get("Host"), bound_host):
                self.close_connection = True
                self._send_json(403, {"error": "host not allowed"})
                return False
            return True

        def _send(self, code: int, data: bytes,
                  content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            for name, value in _SECURITY_HEADERS:
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _send_json(self, code: int, payload: dict) -> None:
            self._send(code, dumps_strict(payload).encode("utf-8"),
                       "application/json")

        def _send_html(self, code: int, body: str) -> None:
            self._send(code, body.encode("utf-8"),
                       "text/html; charset=utf-8")

        def do_GET(self):  # noqa: N802 - stdlib handler name
            if not self._guard():
                return
            # A GET body is never read; leftover bytes would poison
            # the next request on a keep-alive connection.
            try:
                if int(self.headers.get("Content-Length") or 0) > 0:
                    self.close_connection = True
            except ValueError:
                self.close_connection = True
            try:
                self._do_get()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # noqa: BLE001 — never drop the socket
                # Provider junk used to reset the connection with no
                # response at all; answer a generic 500 instead and
                # never leak internals (paths, journal locations).
                self.close_connection = True
                try:
                    self._send_json(500, {"error": "internal error"})
                except Exception:  # noqa: BLE001, S110 — socket gone
                    pass

        def _do_get(self):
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
                except Exception:  # noqa: BLE001
                    self._send_json(500, {"error": "evidence "
                                                  "unavailable"})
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
                except Exception:  # noqa: BLE001
                    self._send_json(500, {"error": "provider error"})
                    return
                if frame is None or not hasattr(frame, "iloc") \
                        or not hasattr(frame, "index"):
                    self._send_json(404, {"error": f"no bars for {tf}"})
                    return
                try:
                    empty = len(frame) == 0
                except Exception:  # noqa: BLE001
                    empty = True
                if empty:
                    self._send_json(404, {"error": f"no bars for {tf}"})
                    return
                if before is not None:
                    try:
                        frame = frame.loc[frame.index <= before]
                    except Exception:  # noqa: BLE001
                        self._send_json(
                            400, {"error": "before does not slice "
                                           "this frame"})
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
                # Align every consumer to the DRAWN bars: corrupt
                # and duplicate bars dropped here shift session
                # spans and structure indices onto the candles
                # the page actually renders.
                cleaned = _cleaned_view(frame)
                if cleaned is None:
                    self._send_json(404, {"error": f"no bars for {tf}"})
                    return
                frame = cleaned
                try:
                    studies = _clean_studies(provider.studies())
                except Exception:  # noqa: BLE001
                    studies = None
                try:
                    structure = measure_workspace(frame)
                except Exception:  # noqa: BLE001
                    structure = {"as_of": None, "bars": len(frame),
                                 "swings": [], "breaks": [],
                                 "liquidity": [], "fvgs": [],
                                 "session_levels": [],
                                 "session_range": {"prior": None,
                                                   "current": None},
                                 "volatility": {"regime": "unknown"},
                                 "expected_path": None,
                                 "missing": [{"what": "structure",
                                              "reason": "measure "
                                              "failed"}]}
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
                    except Exception:  # noqa: BLE001
                        states[tf] = {"tf": tf, "available": False,
                                      "reason": "provider error"}
                        continue
                    try:
                        no_bars = frame is None \
                            or not hasattr(frame, "iloc") \
                            or len(frame) == 0
                    except Exception:  # noqa: BLE001
                        no_bars = True
                    if no_bars:
                        states[tf] = {"tf": tf, "available": False,
                                      "reason": "no bars"}
                        continue
                    try:
                        states[tf] = mtf_state(frame, tf=tf)
                    except Exception:  # noqa: BLE001
                        states[tf] = {"tf": tf, "available": False,
                                      "reason": "measure failed"}
                self._send_json(200, {"tfs": states})
                return
            if path == "/api/status":
                try:
                    raw = provider.status()
                except Exception:  # noqa: BLE001
                    self._send_json(500, {"error": "provider error"})
                    return
                if not isinstance(raw, dict):
                    self._send_json(500, {"error": "provider error"})
                    return
                tfs_raw = raw.get("tfs")
                payload = compute_status(
                    server_time=raw.get("server_time")
                    if isinstance(raw.get("server_time"), str) else "",
                    market_open=raw.get("market_open") is True,
                    last_bars={tf: tfs_raw.get(tf)
                               for tf in TF_ORDER}
                    if isinstance(tfs_raw, dict) else {})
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
                    rows = hook()
                except Exception:  # noqa: BLE001 — provider read
                    self._send_json(500, {"error": "provider error"})
                    return
                if rows is None:
                    rows = []
                if not isinstance(rows, (list, tuple)):
                    self._send_json(500, {"error": "provider error"})
                    return
                self._send_json(200, {"divergences": list(rows)})
                return
            self._send_json(404, {"error": "unknown path"})

        def do_POST(self):  # noqa: N802 - stdlib handler name
            if not self._guard():
                return
            # The one write is never keep-alive: unread/extra body
            # bytes cannot smuggle a second request.
            self.close_connection = True
            try:
                self._do_post()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # noqa: BLE001
                try:
                    self._send_json(500, {"status": "error",
                                          "error": "internal error"})
                except Exception:  # noqa: BLE001, S110 — socket gone
                    pass

        def _do_post(self):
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
            if isinstance(code, bool) or not isinstance(code, int) \
                    or not 100 <= code <= 599 \
                    or not isinstance(payload, dict):
                self._send_json(500, {"status": "error",
                                      "error": "internal error"})
                return
            self._send_json(code, payload)

        def _method_not_allowed(self) -> None:
            if not self._guard():
                return
            self.close_connection = True
            self._send_json(405, {"error": "terminal is read-only"})

        do_PUT = _method_not_allowed  # noqa: N802
        do_DELETE = _method_not_allowed  # noqa: N802
        do_PATCH = _method_not_allowed  # noqa: N802
        do_HEAD = _method_not_allowed
        do_OPTIONS = _method_not_allowed

    return TerminalHandler


class TerminalServer:
    """A terminal server bound to one provider, localhost-first."""

    def __init__(self, provider, *, host: str = "127.0.0.1",
                 port: int = 8899, instrument: str = "XAUUSD"):
        # host="" binds EVERY interface in socketserver — a blank
        # config must never silently become LAN exposure.
        if not isinstance(host, str) or not host.strip():
            raise ValueError("terminal host must be a non-empty string")
        if isinstance(port, bool) or not isinstance(port, int) \
                or not 0 <= port <= 65535:
            raise ValueError("terminal port must be an int in [0, 65535]")
        self._provider = provider
        self._instrument = instrument
        self.host = host.strip()
        self._requested_port = port
        self._httpd = self._bind()
        self.port = self._httpd.server_address[1]
        self._thread: Thread | None = None
        self._closed = False

    def _bind(self):
        httpd = ThreadingHTTPServer(
            (self.host, self._requested_port),
            make_handler(self._provider, self._instrument, self.host))
        httpd.daemon_threads = True
        return httpd

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}/"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> str:
        """Start serving in a daemon thread; idempotent.

        Restarting after stop() rebinds: serving on the closed
        socket died in the thread while start() still returned
        the URL as if live.
        """
        if self.running:
            return self.url
        if self._closed:
            self._httpd = self._bind()
            self.port = self._httpd.server_address[1]
            self._closed = False
        self._thread = Thread(target=self._httpd.serve_forever,
                              kwargs={"poll_interval": 0.25},
                              daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        """Stop serving; safe to call when never started, twice."""
        if self._closed:
            return
        self._closed = True
        if self._thread is not None:
            self._httpd.shutdown()
            self._thread = None
        self._httpd.server_close()
