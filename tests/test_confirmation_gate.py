"""STATE 4 confirmation machine in the live order path (survey 3.4).

The machine (``goldenswing/live/confirmation.py``) already runs in
the live path: the funding report (``live/funding.py``) calls
``evaluate_confirmation`` on the entry frame and carries its verdict
as ``confirm_decision`` — but the runner only LOGGED it (and armed
PullbackWatch on a below-floor runaway).  The overlap windows and
the MISSED rule gated no trade: a candidate whose chain the machine
had called dead still ordered.

The gate (``confirmation_gate_action`` in ``live/confirmation.py``,
applied in ``_run_one_playbook`` beside the manipulation filter,
before the Judgment seam) makes the verdict consequential:

* ``confirm`` / no verdict (the machine never evaluated — no sweep
  + displacement on the entry frame) / a verdict in the other
  direction -> the candidate proceeds as before.  The machine
  governs only the chain it evaluated; it never invents a
  universal sweep requirement.
* ``wait_retracement`` / ``wait_structure`` / ``wait_fvg`` /
  ``complex_pullback`` -> this fire is deferred (no order, the
  setup's lifecycle untouched — re-evaluated on the next fire).
* ``stale`` / ``mitigated`` / ``missed`` / ``invalid`` -> this
  fire is refused (the chain is dead — MISSED means do NOT chase).

The drive mirrors ``test_confluence_rework.py::_drive_floor``: one
stub signal through ``_run_one_playbook`` with the diagnosed
take-shape score (continuation arm), a real zone context, and a
hand-built funding report carrying the machine's verdict.
"""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd

from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.live.asymmetry import AsymmetryScore, ComponentResult
from goldenswing.live.funding import FundingReport
from goldenswing.live.zones import StructuralZone

# ------------------------------------------------------------ frames

def _frame(closes, *, end="2026-10-21 13:00", freq="1h", spread=0.6,
           volume=1000.0):
    """OHLC frame from closes (same shape as the confluence-rework
    harness: opens sit at the prev-close/close midpoint so turning
    bars are STRICT local extremes)."""
    rows = []
    prev = closes[0]
    for c in closes:
        o = (prev + c) / 2.0
        rows.append((o, max(o, c) + spread / 2.0,
                     min(o, c) - spread / 2.0, c, volume))
        prev = c
    idx = pd.date_range(end=end, periods=len(closes), freq=freq,
                        tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close",
                                       "volume"], index=idx)


# ------------------------------------------------------------- runner

class _FakeExecutor:
    def __init__(self):
        self.orders = []
        self._ticket = 9000
        self._positions = []

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def place_order(self, request):
        from goldenswing.execution.executor import OrderResult, Position
        self._ticket += 1
        self.orders.append({"ticket": self._ticket,
                            "volume": request.volume,
                            "kind": request.order_kind,
                            "price": request.order_price,
                            "sl": request.stop_loss,
                            "alert_id": request.alert_id})
        self._positions.append(Position(
            ticket=self._ticket, symbol=request.symbol,
            direction=request.direction, volume=request.volume,
            entry_price=request.entry_ref or request.order_price,
            sl=request.stop_loss, tp=request.take_profit,
            magic=request.magic, alert_id=request.alert_id))
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref
                           or request.order_price,
                           volume=request.volume)

    def modify_sl(self, ticket, sl, tp=None):
        from goldenswing.execution.executor import OrderResult
        return OrderResult(True, ticket=ticket)

    def cancel_pending(self, ticket):
        from goldenswing.execution.executor import OrderResult
        self._positions = [p for p in self._positions
                           if p.ticket != ticket]
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        from goldenswing.execution.executor import OrderResult
        return OrderResult(True, ticket=ticket)


def _feed():
    return SimpleNamespace(
        account_state=lambda: {"equity": 10000.0, "balance": 10000.0,
                               "free_margin": 10000.0, "login": 555001,
                               "trade_mode": 0},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0)


def _runner(tmp_path, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False, reader_enabled=False, **cfg_kw)
    runner = MT5Runner(cfg, feed=_feed(), executor=_FakeExecutor())
    runner._send_alert = lambda *a, **k: None
    runner._build_chart = lambda *a, **k: (None, None)
    return runner


class _StubPB:
    session_scope = "any"
    hunting_ground = SimpleNamespace(excluded=[], bonuses={})

    def __init__(self, name, sig):
        self.name = name
        self._sig = sig

    def live_signal(self, states, t, df=None):
        return [self._sig]

    def check_live_signal(self, signal, ctx):
        return True, ""


class _FloorEngine:
    """Engine double: hard lines pass, confluence is a stub number."""

    def hard_line_findings(self, pb, sig, ctx, spread_px=None):
        return [{"check": "hard_line", "ok": True, "reason": "",
                 "group": "hard_lines"}]

    def hard_line_check(self, pb, sig, ctx, spread_px=None):
        return True, ""

    def score_live_signal(self, pb, sig, ctx, hierarchy_verdict=None):
        return 80.0, ["stub"]


def _fake_asym(total, *, structure, efficiency, pullback, location,
               session=10.0, macro=5.0):
    comps = {}
    for name, pts, mx in (("structure", structure, 30.0),
                          ("efficiency", efficiency, 25.0),
                          ("pullback", pullback, 15.0),
                          ("location", location, 15.0),
                          ("session", session, 10.0),
                          ("macro", macro, 5.0)):
        comps[name] = ComponentResult(name, float(pts), float(mx))
    return AsymmetryScore(total=float(total), direction=1,
                          flipped=False, components=comps)


_DIAGNOSED = {"total": 69.54, "structure": 22.7, "efficiency": 13.24,
              "pullback": 15.0, "location": 3.6}


def _point3_frames():
    """The acceptance geometry from the confluence-rework harness:
    decline into a fresh H4 POI, price lingering inside it.  No
    close anywhere breaks a swing high — there is no structural
    break for a chain to confirm, so the funding detectors stay
    quiet and the hand-built report is the only verdict."""
    d1_closes = [4320.0 - 7.0 * i for i in range(30)]
    d1_closes[-1] = 4115.0
    d1 = _frame(d1_closes, freq="1d", spread=6.0)
    d1.iloc[3, d1.columns.get_loc("low")] = 4090.0
    h4_closes = [4250.0 - 3.4 * i for i in range(40)]
    h4 = _frame(h4_closes, freq="4h", spread=4.0)
    h1_closes = [4250.0 - 9.0 * i for i in range(15)]
    h1_closes += [4120.0, 4112.0, 4116.0, 4110.0, 4114.0, 4112.0,
                  4115.0, 4110.0, 4116.0, 4120.0]
    h1 = _frame(h1_closes, spread=1.2)
    h1["volume"] = 1000.0
    h1.iloc[-1, h1.columns.get_loc("volume")] = 1400.0
    rows = []
    p = 4126.0
    for i in range(30):
        p -= 0.4
        rows.append((p + 0.4, p + 0.7, p - 0.7, p, 1000.0))
    rows.append((4116.0, 4117.0, 4101.0, 4114.0, 1200.0))
    rows.append((4114.0, 4115.5, 4102.0, 4113.0, 1150.0))
    rows.append((4113.0, 4116.0, 4108.0, 4115.0, 1100.0))
    idx = pd.date_range(end="2026-10-21 13:00", periods=len(rows),
                        freq="15min", tz="UTC")
    m15 = pd.DataFrame(rows, columns=["open", "high", "low", "close",
                                      "volume"], index=idx)
    return {"H1": h1, "M15": m15, "H4": h4, "D1": d1}


def _drive(tmp_path, *, funding):
    """One stub signal through _run_one_playbook with a stubbed
    asymmetry score (the diagnosed take shape, continuation arm)
    and a hand-built funding report carrying the machine's
    verdict.  Returns (runner, stats, funnel evaluation records).
    """
    from goldenswing.playbooks.base import EngineContext
    runner = _runner(tmp_path)
    # Judgment shadow: confirmation-gate pin, not judgment's
    # verdict (see confluence _drive_floor).
    runner.cfg.judgment_mode = "shadow"
    frames = _point3_frames()
    zone = StructuralZone(
        tf="H4", side="support", level=4110.0, top=4122.0,
        bottom=4098.0, score=85.0, tier="MAJOR", status="active",
        touches=0, atr=12.0, displacement_atr=2.5,
        departure_atr=2.5, swing_ts="2026-10-18T00:00:00+00:00")
    runner._structural_zones = [zone]
    runner._stack = SimpleNamespace(frames=frames)
    runner._last_tick = {"mid": 4114.0, "spread": 0.3,
                         # Tick clock = frame clock (Wed 13:00 UTC):
                         # a timeless tick fell back to the wall
                         # clock, so the Friday-close gate refused
                         # these orders whenever the suite ran
                         # Fri >= 15:00 ET (battery58).
                         "time": "2026-10-21T13:00:00+00:00"}
    runner._score_for = lambda **kw: _fake_asym(**_DIAGNOSED)
    h1 = frames["H1"]
    sig = SimpleNamespace(
        direction=1, score=72.0, entry_ref=4114.0,
        invalidation=4090.0, targets=[4180.0], atr=12.0,
        index=len(h1) - 1, factors=["retest"])
    pb = _StubPB("fvg_midline", sig)
    verdict = {
        "allowed": True, "bias_d1": -1, "bias_h4": 1,
        "regime": "trend", "direction": 1,
        "zone": {"top": 4122.0, "bottom": 4098.0, "level": 4110.0},
        "major_zone": zone.to_dict(),
        "trigger": "retest", "entry": 4114.0, "stop": 4090.0,
        "target": 4180.0, "risk": 24.0, "entry_clock": "M15",
        "session": {}, "amd_phase": "accumulation",
        "qm": {"status": "none"}, "volume": {"volume_ratio": 1.2},
        "dxy_corr": -0.35, "urgency": None,
        "arm": "continuation",
    }
    ctx = EngineContext(df=h1, states=[], years=1.0,
                        instrument="XAUUSD")
    stats: dict = {"signals": 0, "gated": 0}
    runner._run_one_playbook(
        pb, sig_ctx=(ctx, _FloorEngine()), frame=h1, t=len(h1) - 1,
        verdict=verdict, stats=stats, zone_d=zone.to_dict(),
        funding=funding)
    evals = [r for r in runner.journal.records()
             if r.get("outcome") == "candidate_emitted"]
    return runner, stats, evals


def _funding(decision, *, runaway=False):
    return FundingReport(confirm_decision=decision,
                         runaway=runaway)


# ------------------------------------------------------- integration

def test_confirm_verdict_proceeds_to_order(tmp_path):
    runner, stats, evals = _drive(
        tmp_path, funding=_funding("confirm"))
    assert stats.get("confirmation_blocked", 0) == 0
    assert len(runner.executor.orders) == 1
    assert evals and evals[-1]["decision"]["result"] == "accepted"


def test_silent_machine_proceeds_to_order(tmp_path):
    # No verdict — the machine never evaluated (no sweep +
    # displacement on the entry frame): the candidate proceeds
    # exactly as before the gate existed.
    runner, stats, evals = _drive(tmp_path, funding=_funding(""))
    assert stats.get("confirmation_blocked", 0) == 0
    assert len(runner.executor.orders) == 1
    assert evals and evals[-1]["decision"]["result"] == "accepted"


def test_no_funding_report_proceeds_to_order(tmp_path):
    # The funding detectors failed upstream: decisions proceed on
    # score alone, as the signal path already promises.
    runner, stats, evals = _drive(tmp_path, funding=None)
    assert stats.get("confirmation_blocked", 0) == 0
    assert len(runner.executor.orders) == 1
    assert evals and evals[-1]["decision"]["result"] == "accepted"


def test_missed_verdict_refuses_dead(tmp_path):
    # MISSED: price ran from the FVG, retracement window
    # exhausted — do NOT chase.  Production sets runaway with
    # the missed verdict; the score here is above the floor,
    # so the §5 PullbackWatch arming does not fire — the
    # refusal below is the gate, not the watch.
    runner, stats, evals = _drive(
        tmp_path, funding=_funding("missed", runaway=True))
    assert stats.get("confirmation_blocked", 0) == 1
    assert len(runner.executor.orders) == 0
    assert stats.get("executed", 0) == 0
    assert evals, "no funnel record for the refused candidate"
    dec = evals[-1]["decision"]
    assert dec.get("result") == "refused"
    assert dec.get("reason_code") == "path.confirmation_dead"
    journal = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "confirmation-dead" in journal
    assert "confirmation missed" in journal


def test_wait_retracement_verdict_defers(tmp_path):
    runner, stats, evals = _drive(
        tmp_path, funding=_funding("wait_retracement"))
    assert stats.get("confirmation_blocked", 0) == 1
    assert len(runner.executor.orders) == 0
    assert stats.get("executed", 0) == 0
    assert evals, "no funnel record for the deferred candidate"
    dec = evals[-1]["decision"]
    assert dec.get("result") == "refused"
    assert dec.get("reason_code") == "path.confirmation_wait"
    journal = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "confirmation-waiting" in journal


def test_stale_verdict_refuses_dead(tmp_path):
    runner, stats, evals = _drive(tmp_path, funding=_funding("stale"))
    assert stats.get("confirmation_blocked", 0) == 1
    assert len(runner.executor.orders) == 0
    assert evals and evals[-1]["decision"].get("reason_code") == \
        "path.confirmation_dead"


def test_complex_pullback_verdict_defers(tmp_path):
    runner, stats, evals = _drive(
        tmp_path, funding=_funding("complex_pullback"))
    assert stats.get("confirmation_blocked", 0) == 1
    assert len(runner.executor.orders) == 0
    assert evals and evals[-1]["decision"].get("reason_code") == \
        "path.confirmation_wait"


# --------------------------------------------------- gate-action unit

def test_gate_action_confirm_and_silent_proceed():
    from goldenswing.live.confirmation import confirmation_gate_action
    assert confirmation_gate_action(
        "confirm", direction=1, verdict_direction=1) == ("proceed", "")
    assert confirmation_gate_action(
        "", direction=1, verdict_direction=1) == ("proceed", "")
    assert confirmation_gate_action(
        None, direction=1, verdict_direction=1) == ("proceed", "")


def test_gate_action_wait_family_defers():
    from goldenswing.live.confirmation import confirmation_gate_action
    for decision in ("wait_retracement", "wait_structure",
                     "wait_fvg", "complex_pullback"):
        assert confirmation_gate_action(
            decision, direction=1, verdict_direction=1) == (
                "wait", "path.confirmation_wait")


def test_gate_action_dead_family_refuses():
    from goldenswing.live.confirmation import confirmation_gate_action
    for decision in ("stale", "mitigated", "missed", "invalid"):
        assert confirmation_gate_action(
            decision, direction=1, verdict_direction=1) == (
                "dead", "path.confirmation_dead")


def test_gate_action_direction_mismatch_proceeds():
    # The machine evaluated the verdict's direction; a verdict
    # about the other side does not speak to this candidate.
    from goldenswing.live.confirmation import confirmation_gate_action
    assert confirmation_gate_action(
        "missed", direction=-1, verdict_direction=1) == ("proceed", "")
    assert confirmation_gate_action(
        "wait_retracement", direction=1,
        verdict_direction=-1) == ("proceed", "")


def test_gate_action_unknown_decision_proceeds():
    # Fail-open: a verdict the gate does not know never refuses
    # a trade by itself.
    from goldenswing.live.confirmation import confirmation_gate_action
    assert confirmation_gate_action(
        "something_new", direction=1,
        verdict_direction=1) == ("proceed", "")
