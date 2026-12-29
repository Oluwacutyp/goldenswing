"""GoldenSwing instrument panel: localhost observability, fresh reads only.

One live page + JSON endpoint showing tier status, gap state, the
unresolved divergence queue (with working resolve buttons), paper P&L
and journal stats. Every request re-reads the journal and sidecar
files directly — no background cache, so the panel can never disagree
with the engine. Readers never take the journal's exclusive lock;
the only mutation (divergence resolve) goes through
:func:`goldenswing.live.divergence_api.handle_resolve_request`, which
journals provenance via ``append_journal_record``.

Binds 127.0.0.1 only and requires a bearer token on every route.
Never a price/trade UI. Run:

    GS_PANEL_TOKEN=... python -m goldenswing.live.instrument_panel \
        --journal data/mt5_journal.jsonl --state-dir data/monitor

Broker recheck: set GS_PANEL_BROKER_STATE_FILE to a JSON file the
runner refreshes with current broker state; absent/unreadable means
the broker is unreachable and resolve returns 503 (never blind-clear).
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from goldenswing.live.divergence_api import (
    BrokerUnavailable, handle_resolve_request)
from goldenswing.live.journal_lock import call_with_timeout
from goldenswing.live.monitor import Baseline, LiveStats, wilson_interval

TIERS = ("NOMINAL", "WATCH", "DEGRADED", "HALT")
BROKER_TIMEOUT_S = 5.0


def _read_records(journal_path: str) -> list[dict]:
    if not os.path.exists(journal_path):
        return []
    out = []
    with open(journal_path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(d, dict):
                out.append(d)
    return out


def _active_tier(stats: LiveStats) -> str:
    """Monitor severity from fresh stats, without logging a check."""
    if stats.consecutive_violations >= 5:
        return "WATCH"
    if stats.trades < 10:
        return "NOMINAL"
    b = Baseline()
    checks = []
    for live, base, n, wins in (
            (stats.respect_rate, b.zone_respect,
             stats.zones_touched, stats.zones_respected),
            (stats.win_rate, b.win_rate, stats.trades, stats.wins)):
        lo95, hi95 = wilson_interval(wins, n, 1.96)
        lo99, hi99 = wilson_interval(wins, n, 2.576)
        checks.append((live, base, lo95, hi95, lo99, hi99))
    bad99 = [c for c in checks if c[0] < c[1] and (c[1] < c[4] or c[1] > c[5])]
    bad95 = [c for c in checks if c[0] < c[1] and (c[1] < c[2] or c[1] > c[3])]
    if bad99 or len(bad95) >= 2:
        return "DEGRADED"
    if bad95:
        return "WATCH"
    return "NOMINAL"


def panel_payload(journal_path: str, state_dir: str) -> dict:
    """Fresh panel state, read directly from disk on every call."""
    records = _read_records(journal_path)
    stats = LiveStats.from_journal(journal_path)  # full replay, no snapshot
    active = _active_tier(stats)

    gap_state = {"open_gap": None}
    gap_path = os.path.join(state_dir, "gap_state.json")
    if os.path.exists(gap_path):
        try:
            with open(gap_path) as f:
                gap_state = json.load(f)
        except (json.JSONDecodeError, ValueError):
            gap_state = {"open_gap": None, "error": "gap_state unreadable"}
    gap_events = []
    gaps_log = os.path.join(state_dir, "data_gaps.jsonl")
    if os.path.exists(gaps_log):
        with open(gaps_log) as f:
            gap_events = [json.loads(x) for x in f if x.strip()][-10:]

    divergences: dict[str, dict] = {}
    for rec in records:
        tid = rec.get("trade_id")
        if not tid:
            continue
        if rec.get("type") == "reconciliation" and rec.get("needs_review"):
            divergences[tid] = {
                "trade_id": tid,
                "divergence_seq": rec.get("seq"),
                "event": rec.get("event"),
                "note": rec.get("note"),
            }
        elif (rec.get("type") == "review"
                and rec.get("event") == "divergence_cleared"):
            divergences.pop(tid, None)

    by_type = Counter(r.get("type", "trade") for r in records)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tiers": [{"name": t, "active": t == active} for t in TIERS],
        "gaps": {"open_gap": gap_state.get("open_gap"),
                 "recent_events": gap_events},
        "divergences": sorted(divergences.values(),
                              key=lambda d: d["divergence_seq"] or 0),
        "paper": {
            "trades": stats.trades, "wins": stats.wins,
            "win_rate": stats.win_rate, "total_r": stats.total_r,
            "avg_r": stats.avg_r,
            "gross_win_r": stats.gross_win_r,
            "gross_loss_r": stats.gross_loss_r,
            "reconciliations": stats.reconciliations,
        },
        "journal": {
            "records": len(records),
            "by_type": dict(sorted(by_type.items())),
            "last_seq": records[-1].get("seq") if records else None,
            "bytes": (os.path.getsize(journal_path)
                      if os.path.exists(journal_path) else 0),
        },
    }


_PAGE = """<!doctype html><html><head><meta charset=utf-8>
<title>GoldenSwing instrument panel</title>
<style>body{font-family:system-ui;margin:2rem;background:#f5f3ff;color:#241243}
.pill{display:inline-block;padding:.3rem .8rem;border-radius:999px;
border:1px solid #7c3aed;margin-right:.4rem;opacity:.45}
.pill.on{opacity:1;background:#7c3aed;color:#fff;font-weight:700}
.card{background:#fff;border-radius:16px;padding:1rem;margin:1rem 0;
box-shadow:0 2px 12px #7c3aed22}button{background:#7c3aed;color:#fff;
border:0;border-radius:999px;padding:.5rem 1rem;cursor:pointer}
pre{white-space:pre-wrap}</style></head><body>
<h1>GoldenSwing instrument panel</h1>
<button id=refresh>Refresh</button> <span id=when></span>
<div class=card><h2>Tier status</h2><div id=tiers></div></div>
<div class=card><h2>Open gaps</h2><pre id=gaps></pre></div>
<div class=card><h2>Pending divergences</h2><div id=divs></div></div>
<div class=card><h2>Paper P&amp;L</h2><pre id=paper></pre></div>
<div class=card><h2>Journal</h2><pre id=journal></pre></div>
<script>
let token = sessionStorage.getItem('gs-panel-token');
if (!token) { token = prompt('Panel token'); sessionStorage.setItem('gs-panel-token', token); }
const H = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'};
async function load() {
  const r = await fetch('/api/instrument-panel', {headers: H});
  if (!r.ok) { document.getElementById('when').textContent = 'error ' + r.status; return; }
  const p = await r.json();
  document.getElementById('when').textContent = p.generated_at;
  document.getElementById('tiers').innerHTML = p.tiers.map(t =>
    `<span class="pill${t.active ? ' on' : ''}">${t.name}</span>`).join('');
  document.getElementById('gaps').textContent = JSON.stringify(p.gaps, null, 2);
  document.getElementById('paper').textContent = JSON.stringify(p.paper, null, 2);
  document.getElementById('journal').textContent = JSON.stringify(p.journal, null, 2);
  const d = document.getElementById('divs');
  d.innerHTML = p.divergences.length ? '' : 'None pending.';
  for (const div of p.divergences) {
    const row = document.createElement('div');
    row.textContent = `${div.trade_id} seq ${div.divergence_seq} — ${div.note || ''} `;
    const btn = document.createElement('button');
    btn.textContent = 'Resolve';
    btn.onclick = async () => {
      const reason = prompt('Reason for clearing this divergence');
      if (!reason) return;
      const resp = await fetch('/api/divergences/resolve', {method: 'POST', headers: H,
        body: JSON.stringify({trade_id: div.trade_id,
          divergence_seq: div.divergence_seq, reason,
          idempotency_key: crypto.randomUUID()})});
      const out = await resp.json();
      alert(resp.status + ' ' + JSON.stringify(out));
      load();
    };
    row.appendChild(btn); d.appendChild(row);
  }
}
document.getElementById('refresh').onclick = load;
load();
</script></body></html>"""


def _broker_fetch(fetch_broker_state):
    """Watchdog-wrapped broker fetch: any failure is BrokerUnavailable."""
    def fetch():
        if fetch_broker_state is None:
            raise BrokerUnavailable("no broker state source configured")
        try:
            return call_with_timeout(fetch_broker_state, BROKER_TIMEOUT_S,
                                     label="broker-state")
        except BrokerUnavailable:
            raise
        except Exception as exc:
            raise BrokerUnavailable(f"broker unreachable: {exc}") from exc
    return fetch


def make_server(journal_path: str, state_dir: str, *, token: str,
                actor: str = "operator", fetch_broker_state=None,
                host: str = "127.0.0.1", port: int = 8765):
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("instrument panel binds localhost only")
    if not token:
        raise ValueError("instrument panel requires a token")
    fetch = _broker_fetch(fetch_broker_state)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _auth_ok(self) -> bool:
            auth = self.headers.get("Authorization", "")
            return auth.startswith("Bearer ") and hmac.compare_digest(
                auth[7:].strip(), token)

        def _send(self, status, body, ctype="application/json"):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self._auth_ok():
                return self._send(401, json.dumps(
                    {"status": "error", "error": "unauthorized"}))
            if self.path == "/":
                return self._send(200, _PAGE, "text/html; charset=utf-8")
            if self.path == "/api/instrument-panel":
                return self._send(200, json.dumps(
                    panel_payload(journal_path, state_dir)))
            return self._send(404, json.dumps({"error": "not found"}))

        def do_POST(self):
            if self.path != "/api/divergences/resolve":
                return self._send(404, json.dumps({"error": "not found"}))
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                body = None
            status, resp = handle_resolve_request(
                {"Authorization": self.headers.get("Authorization", "")},
                body, journal_path=journal_path, fetch_broker_state=fetch,
                actor_from_token={token: actor})
            return self._send(status, json.dumps(resp))

    return ThreadingHTTPServer((host, port), Handler)


# Back-compat alias named in early drafts/tests.
build_panel = panel_payload


def _broker_state_file_fetch():
    path = os.environ.get("GS_PANEL_BROKER_STATE_FILE")
    if not path:
        return None

    def fetch():
        with open(path) as f:
            return json.load(f)
    return fetch


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--journal", default="data/mt5_journal.jsonl")
    ap.add_argument("--state-dir", default="data/monitor")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    token = os.environ.get("GS_PANEL_TOKEN", "")
    if not token:
        raise SystemExit("set GS_PANEL_TOKEN")
    srv = make_server(
        args.journal, args.state_dir, token=token,
        actor=os.environ.get("GS_PANEL_ACTOR", "operator"),
        fetch_broker_state=_broker_state_file_fetch(), port=args.port)
    print(f"instrument panel on http://127.0.0.1:{args.port} (token auth)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
