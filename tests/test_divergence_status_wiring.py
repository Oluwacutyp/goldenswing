"""Divergence endpoint + trade-desk status wiring (round 3 lane).

Proves both formerly test-only modules serve through the real
surfaces: POST /api/divergences/resolve + GET /api/divergences on
the terminal server (provider hook wired by the runner), and the
narrative trade desk inside /status details.
"""
import http.client
import json

import pytest

from goldenswing.charts.terminal_server import TerminalServer
from goldenswing.live.divergence_api import (
    handle_resolve_request,
    list_active_divergences,
)
from goldenswing.live.journal_lock import append_journal_record
from goldenswing.live.monitor import JOURNAL_RECORD_VERSION
from goldenswing.live.reconcile import DIVERGENCE
from goldenswing.live.status import build_snapshot, format_trade_desk

TOKEN = "dash-secret"


def _seed(jp, trade_id="t-0007"):
    return append_journal_record(str(jp), {
        "v": JOURNAL_RECORD_VERSION, "type": "reconciliation",
        "event": DIVERGENCE, "trade_id": trade_id,
        "needs_review": True, "detected_at": "2026-12-12T00:00:00+00:00",
        "note": "DIVERGENCE: journal closed but broker shows open"})


class _Provider:
    """Terminal provider with the divergence hook wired the way the
    runner wires it: real journal file + broker recheck callable."""

    def __init__(self, journal_path, token=TOKEN):
        self.journal_path = str(journal_path)
        self.token = token

    def frames(self, tf):
        return None

    def studies(self):
        return None

    def status(self):
        return {"server_time": "2026-12-12T00:00:00+00:00",
                "market_open": False, "tfs": {}}

    def divergences(self):
        return list_active_divergences(self.journal_path)

    def divergence_resolve(self, headers, body):
        return handle_resolve_request(
            headers, body, journal_path=self.journal_path,
            fetch_broker_state=lambda: {"positions": []},
            actor_from_token=self.token or None)


class _BareProvider(_Provider):
    divergences = None
    divergence_resolve = None


@pytest.fixture()
def server(tmp_path):
    jp = tmp_path / "mt5_journal.jsonl"
    seq = _seed(jp)
    srv = TerminalServer(_Provider(jp), host="127.0.0.1", port=0)
    srv.start()
    yield srv, jp, seq
    srv.stop()


def _req(srv, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection(srv.host, srv.port, timeout=10)
    payload = json.dumps(body) if body is not None else None
    conn.request(method, path, body=payload, headers=headers or {})
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, json.loads(data) if data else {}


def test_list_active_divergences_reads_real_journal(tmp_path):
    jp = tmp_path / "j.jsonl"
    seq = _seed(jp)
    rows = list_active_divergences(str(jp))
    assert rows == [{
        "trade_id": "t-0007", "divergence_seq": seq,
        "event": DIVERGENCE,
        "note": "DIVERGENCE: journal closed but broker shows open",
        "detected_at": "2026-12-12T00:00:00+00:00"}]
    # A clearance closes it — the list is the live truth, not a cache.
    append_journal_record(str(jp), {
        "v": JOURNAL_RECORD_VERSION, "type": "review",
        "event": "divergence_cleared", "trade_id": "t-0007"})
    assert list_active_divergences(str(jp)) == []


def test_terminal_serves_divergence_list_and_resolve(server):
    srv, jp, seq = server
    code, payload = _req(srv, "GET", "/api/divergences")
    assert code == 200
    assert [d["trade_id"] for d in payload["divergences"]] == ["t-0007"]
    assert payload["divergences"][0]["divergence_seq"] == seq

    body = {"trade_id": "t-0007", "divergence_seq": seq,
            "reason": "closed stray broker position manually",
            "idempotency_key": "wire-1"}
    # No token: fail closed, nothing journaled.
    code, _ = _req(srv, "POST", "/api/divergences/resolve", body)
    assert code == 401
    # Real token: resolves through the real journal.
    code, payload = _req(
        srv, "POST", "/api/divergences/resolve", body,
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"})
    assert code == 200 and payload["status"] == "resolved"
    code, payload = _req(srv, "GET", "/api/divergences")
    assert payload["divergences"] == []
    # Idempotent replay returns duplicate, never a second clearance.
    code, payload = _req(
        srv, "POST", "/api/divergences/resolve", body,
        headers={"Authorization": f"Bearer {TOKEN}"})
    assert code == 200 and payload["status"] == "duplicate"
    with open(jp) as f:
        records = [json.loads(line) for line in f if line.strip()]
    cleared = [r for r in records
               if r.get("event") == "divergence_cleared"]
    assert len(cleared) == 1
    assert cleared[0]["channel"] == "dashboard"


def test_terminal_without_hook_stays_read_only(tmp_path):
    srv = TerminalServer(_BareProvider(tmp_path / "j.jsonl"),
                         host="127.0.0.1", port=0)
    srv.start()
    try:
        code, _ = _req(srv, "POST", "/api/divergences/resolve",
                       {"trade_id": "t", "divergence_seq": 1,
                        "reason": "r", "idempotency_key": "k"})
        assert code == 405
        code, _ = _req(srv, "GET", "/api/divergences")
        assert code == 404
        code, _ = _req(srv, "POST", "/api/frames", {})
        assert code == 405
    finally:
        srv.stop()


def test_runner_provider_wires_real_journal_and_broker(tmp_path):
    """The runner's own terminal_provider carries the hook, bound to
    cfg.journal_path, the executor as broker recheck, and the
    configured dashboard token (fail-closed when unset)."""
    from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig

    jp = tmp_path / "mt5_journal.jsonl"
    seq = _seed(jp)
    runner = MT5Runner.__new__(MT5Runner)
    runner.cfg = MT5RunnerConfig(journal_path=jp,
                                 dashboard_token=TOKEN)
    runner._stack = None
    runner._latest_studies = None

    class _Exec:
        def positions(self, symbol=None):
            return []

    runner.executor = _Exec()
    provider = runner.terminal_provider()
    assert [d["trade_id"] for d in provider.divergences()] == ["t-0007"]
    code, payload = provider.divergence_resolve(
        {"Authorization": f"Bearer {TOKEN}"},
        {"trade_id": "t-0007", "divergence_seq": seq,
         "reason": "reviewed on the terminal",
         "idempotency_key": "runner-1"})
    assert code == 200 and payload["status"] == "resolved"
    assert provider.divergences() == []

    # No token configured: every resolve is refused (fail closed).
    runner.cfg = MT5RunnerConfig(journal_path=jp, dashboard_token="")
    provider = runner.terminal_provider()
    code, _ = provider.divergence_resolve(
        {"Authorization": "Bearer anything"},
        {"trade_id": "t-0007", "divergence_seq": seq,
         "reason": "x", "idempotency_key": "runner-2"})
    assert code == 401

    # Broker unreachable: 503, key stays retryable, no clearance.
    seq2 = _seed(jp, trade_id="t-0009")
    runner.cfg = MT5RunnerConfig(journal_path=jp,
                                 dashboard_token=TOKEN)
    runner.executor = None
    provider = runner.terminal_provider()
    code, _ = provider.divergence_resolve(
        {"Authorization": f"Bearer {TOKEN}"},
        {"trade_id": "t-0009", "divergence_seq": seq2,
         "reason": "x", "idempotency_key": "runner-3"})
    assert code == 503
    assert [d["trade_id"] for d in provider.divergences()] == ["t-0009"]


# ---------------------------------------------------------- trade desk

def _narrative_payload():
    return {
        "regime": "trend_up", "regime_since": "2026-12-11T20:00:00Z",
        "regime_lock_remaining_h1": 3, "breakout_confirm_count": 2,
        "state": 6, "state_since": "2026-12-12T01:00:00Z",
        "state_narrative": "managing toward opposing supply",
        "direction": 1,
        "zone": {"tf": "H4", "level": 4200.0, "score": 88,
                 "tier": "MAJOR", "touches": 2,
                 "displacement_atr": 2.1, "age_d1": 1.5,
                 "mitigation_status": "active"},
        "opposing": {"tf": "D1", "level": 4240.0, "score": 91,
                     "tier": "MAJOR", "touches": 3,
                     "displacement_atr": 2.8, "age_d1": 4.0,
                     "mitigation_status": "active"},
        "management": {"tp1": 4220.0, "tp1_r": 1.0, "tp1_pct": 0.5,
                       "tp2": 4232.0, "tp2_r": 1.6, "tp2_pct": 0.5,
                       "tp3": None, "style": "swing",
                       "breakeven": "armed", "trailing": "H1",
                       "runner": "no", "next_action": "take TP1"},
        "entry": {"entry_type": "limit", "price": 4208.0,
                  "stop": 4196.0, "targets": [4220.0, 4232.0, None],
                  "invalidation": 4195.0, "plan": {}},
    }


def test_format_trade_desk_verdict_first_only_present_rows():
    snap = build_snapshot(
        narrative=_narrative_payload(),
        tp_adjustment={"opposing_r": 2.7, "opposing_distance_price": 32.0,
                       "opposing_distance_atr": 3.2,
                       "log": "opposing MAJOR at +2.7R, TP3 removed"},
        trade={"direction": 1, "lots": 0.02, "entry_price": 4208.0,
               "stop": 4196.0, "entry_type": "limit"},
        current={"price": 4216.0, "pnl_r": 0.67},
        margin={"equity": 500.0})
    out = format_trade_desk(snap)
    assert out is not None
    lines = out.splitlines()
    # Verdict first: direction, price vs entry, R, state.
    assert lines[0].startswith("Verdict:")
    assert "LONG" in lines[0] and "+0.7R" in lines[0]
    assert "MANAGEMENT" in lines[0]
    # Only rows with something to say: no n/a padding anywhere.
    assert "n/a" not in out
    assert "trend_up" in out
    assert "Opposing zone" in out and "4240.0" in out
    assert "TP1: 4220.0" in out and "TP2: 4232.0" in out
    assert "next action: take TP1" in out
    # Absent blocks stay absent (no footprint/feed/journal rows).
    assert "Footprint" not in out and "Feed:" not in out


def test_format_trade_desk_none_when_flat():
    assert format_trade_desk(build_snapshot()) is None
    assert format_trade_desk({}) is None


def test_runner_trade_desk_line_from_live_state(tmp_path):
    from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
    from goldenswing.live.narrative import NarrativeState

    runner = MT5Runner.__new__(MT5Runner)
    runner.cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl")
    runner._narrative_states = {}
    runner._last_tick = {"mid": 4216.0}
    runner.executor = None
    runner.feed = None
    # Flat: no section at all.
    assert runner.trade_desk_line() is None

    state = NarrativeState()
    payload = _narrative_payload()
    for key, value in payload.items():
        if hasattr(state, key):
            setattr(state, key, value)
    runner._narrative_states = {777: state}

    class _Pos:
        ticket = 777
        direction = 1
        volume = 0.02
        entry_price = 4208.0
        sl = 4196.0
        risk_money = 24.0

    class _Exec:
        def positions(self, symbol=None):
            return [_Pos()]

    runner.executor = _Exec()
    out = runner.trade_desk_line()
    assert out is not None
    assert out.splitlines()[0].startswith("Verdict:")
    assert "LONG" in out and "MANAGEMENT" in out
    assert "n/a" not in out


def test_status_details_carries_trade_desk_only_when_present():
    from goldenswing.alerts.commands import CommandContext
    from goldenswing.execution.mt5_commands import _mt5_status

    class _Ctrl:
        def get_live_config(self):
            return {}

        def blocked_stats(self):
            return {}

        def trade_desk_line(self):
            return "Verdict: LONG 0.02 @ 4208.0, now 4216.0 (+0.7R)"

    ctx = CommandContext(mt5_control=_Ctrl())
    out = _mt5_status(ctx, ["details"]).text
    assert "Trade Desk" in out
    assert "Verdict: LONG 0.02" in out

    class _FlatCtrl(_Ctrl):
        def trade_desk_line(self):
            return None

    out = _mt5_status(CommandContext(mt5_control=_FlatCtrl()),
                      ["details"]).text
    assert "Trade Desk" not in out
