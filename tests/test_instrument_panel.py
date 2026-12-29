"""Instrument panel: fresh reads, token auth, resolve CAS/replay/503."""
import json
import threading
import urllib.request
import urllib.error

import pytest

from goldenswing.live.divergence_api import BrokerUnavailable
from goldenswing.live.instrument_panel import (
    build_panel, make_server, panel_payload)
from goldenswing.live.journal_lock import append_journal_record
from goldenswing.live.monitor import JOURNAL_RECORD_VERSION
from goldenswing.live.reconcile import DIVERGENCE

TOKEN = "panel-token-test"


def _seed(tmp_path):
    jp = str(tmp_path / "journal.jsonl")
    state = tmp_path / "state"
    state.mkdir()
    (state / "gap_state.json").write_text(json.dumps(
        {"open_gap": {"started_at": "2026-12-29T00:00:00+00:00",
                      "h4_gap_bars": 2, "heat_at_start_pct": 0.0,
                      "alerted": False}}))
    append_journal_record(jp, {"v": JOURNAL_RECORD_VERSION, "type": "trade",
                               "trade_id": "t-1", "r_multiple": 1.5})
    seq = append_journal_record(jp, {
        "v": JOURNAL_RECORD_VERSION, "type": "reconciliation",
        "event": DIVERGENCE, "trade_id": "t-1", "needs_review": True,
        "note": "journal closed but broker shows open"})
    return jp, str(state), seq


def test_payload_fresh_tiers_gaps_divergences_paper_journal(tmp_path):
    jp, state, seq = _seed(tmp_path)
    p = panel_payload(jp, state)
    assert [t["name"] for t in p["tiers"]] == [
        "NOMINAL", "WATCH", "DEGRADED", "HALT"]
    assert sum(t["active"] for t in p["tiers"]) == 1
    assert p["gaps"]["open_gap"]["h4_gap_bars"] == 2
    assert p["divergences"][0]["trade_id"] == "t-1"
    assert p["divergences"][0]["divergence_seq"] == seq
    assert p["paper"]["trades"] == 1 and p["paper"]["total_r"] == 1.5
    assert p["journal"]["records"] == 2
    # Fresh read: a new record appears without any cache invalidation.
    append_journal_record(jp, {"v": JOURNAL_RECORD_VERSION, "type": "trade",
                               "trade_id": "t-2", "r_multiple": -0.5})
    p2 = panel_payload(jp, state)
    assert p2["journal"]["records"] == 3 and p2["paper"]["total_r"] == 1.0


def _serve(tmp_path, broker):
    jp, state, seq = _seed(tmp_path)
    srv = make_server(jp, state, token=TOKEN, actor="operator-1",
                      fetch_broker_state=broker, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, jp, seq, f"http://127.0.0.1:{srv.server_address[1]}"


def _req(url, method="GET", body=None, token=TOKEN):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_http_auth_panel_resolve_replay(tmp_path):
    srv, jp, seq, base = _serve(tmp_path, lambda: {"open": []})
    try:
        assert _req(base + "/api/instrument-panel", token="wrong")[0] == 401
        status, body = _req(base + "/api/instrument-panel")
        assert status == 200
        assert json.loads(body)["divergences"][0]["divergence_seq"] == seq
        status, html = _req(base + "/")
        assert status == 200 and "GoldenSwing" in html
        payload = {"trade_id": "t-1", "divergence_seq": seq,
                   "reason": "checked broker flat",
                   "idempotency_key": "panel-key-1"}
        status, body = _req(base + "/api/divergences/resolve",
                            "POST", payload)
        assert status == 200 and json.loads(body)["status"] == "resolved"
        status, body = _req(base + "/api/divergences/resolve",
                            "POST", payload)
        assert status == 200 and json.loads(body)["status"] == "duplicate"
        records = [json.loads(x) for x in open(jp) if x.strip()]
        cleared = [r for r in records if r.get("event") == "divergence_cleared"]
        assert len(cleared) == 1
        assert cleared[0]["cleared_by"] == "operator-1"
        assert cleared[0]["reason"] == "checked broker flat"
        p = json.loads(_req(base + "/api/instrument-panel")[1])
        assert p["divergences"] == []
    finally:
        srv.shutdown()


def test_http_broker_down_503_unresolved(tmp_path):
    def down():
        raise BrokerUnavailable("broker unreachable")
    srv, jp, seq, base = _serve(tmp_path, down)
    try:
        payload = {"trade_id": "t-1", "divergence_seq": seq,
                   "reason": "checked", "idempotency_key": "panel-key-2"}
        status, _ = _req(base + "/api/divergences/resolve", "POST", payload)
        assert status == 503
        p = json.loads(_req(base + "/api/instrument-panel")[1])
        assert len(p["divergences"]) == 1
    finally:
        srv.shutdown()


def test_localhost_only(tmp_path):
    jp, state, _ = _seed(tmp_path)
    with pytest.raises(ValueError):
        make_server(jp, state, token=TOKEN, host="0.0.0.0", port=0)
