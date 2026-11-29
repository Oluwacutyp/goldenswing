"""Survey finding 3.1: the hierarchy gate is a PAPER gate, never live.

``ConfluenceEngine.gate_live_signal`` presented itself as "The context
gates for a live (un-simulated) signal", but the live MT5 path never
called it: the three mt5_runner call sites only reached it through
engine doubles that lacked the hard-line seam, and the paper/backtest
runner was its only real caller.  The gate is renamed
``gate_paper_signal`` and the live path's three fallback sites
(``_run_one_playbook``, ``_execute_qm_m5_candidate``,
``_execute_qm_d1_candidate``) call the hard-line seam directly.

These tests pin that shape:
- the old name is gone from the package and the paper name is absent
  from the live runner (failing-first: on pristine the old name is
  everywhere and the paper name nowhere);
- the live path proceeds on a double that exposes the hard-line seam
  while refusing (by raising) if the paper gate is ever invoked
  (controls: they pass on pristine too, because pristine already
  preferred the hard-line seam when the double had one — what they
  prove is the seam is the only route the live path takes).
"""

from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDENSWING = REPO_ROOT / "goldenswing"


def _read(rel: str) -> str:
    return (GOLDENSWING / rel).read_text()


def test_old_live_gate_name_is_gone_from_package():
    """No ``gate_live_signal`` anywhere under goldenswing/."""
    hits = []
    for path in sorted(GOLDENSWING.rglob("*.py")):
        if "gate_live_signal" in path.read_text():
            hits.append(str(path.relative_to(REPO_ROOT)))
    assert hits == [], f"old live-gate name still present: {hits}"


def test_paper_gate_defined_and_absent_from_live_runner():
    """``gate_paper_signal`` is the engine method and the paper
    runner's call — and it never appears in the live runner."""
    confluence = _read("confluence.py")
    assert "def gate_paper_signal(" in confluence
    runner = _read("execution/runner.py")
    assert "gate_paper_signal(" in runner
    live_runner = _read("execution/mt5_runner.py")
    assert "gate_paper_signal" not in live_runner
    assert "gate_live_signal" not in live_runner


class _RaisingPaperGate:
    """Engine double for the live path: the hard-line seam passes,
    the paper gate raises if the live path ever invokes it."""

    def hard_line_findings(self, pb, sig, ctx, spread_px=None):
        return [{"check": "hard_line", "ok": True, "reason": "",
                 "group": "hard_lines"}]

    def hard_line_check(self, pb, sig, ctx, spread_px=None):
        return True, ""

    def score_live_signal(self, pb, sig, ctx, hierarchy_verdict=None):
        return 80.0, ["stub"]

    def gate_paper_signal(self, *a, **k):
        raise AssertionError(
            "live path invoked the paper-only gate")


def _mt5_runner(tmp_path):
    from mt5_fakes import FakeMT5

    from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
    from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig

    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        execute_playbooks=("fvg_midline",),
        news_pause_enabled=False,
        golden_swing_confirm_enabled=False)
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    return MT5Runner(cfg, feed=feed, executor=_Exec(),
                     senders=[_Sender()])


class _Exec:
    def symbol_spec(self, symbol):
        from goldenswing.execution.risk import gold_spec

        return gold_spec()

    def positions(self, symbol=None):
        return []

    def place_order(self, request):
        from goldenswing.execution.executor import OrderResult

        return OrderResult(True, ticket=9001,
                           price=request.entry_ref, volume=0.01)

    def cancel_pending(self, ticket):
        from goldenswing.execution.executor import OrderResult

        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        from goldenswing.execution.executor import OrderResult

        return OrderResult(True, ticket=ticket)

    def modify_sl(self, ticket, sl, tp=None):
        from goldenswing.execution.executor import OrderResult

        return OrderResult(True, ticket=ticket)


class _Sender:
    def __init__(self):
        self.photos = []
        self.texts = []

    def send_photo(self, png, caption):
        from types import SimpleNamespace as NS

        self.photos.append((png, caption))
        return NS(delivered=True, detail="")

    def send_text(self, text, reply_markup=None):
        from types import SimpleNamespace as NS

        self.texts.append(text)
        return NS(delivered=True, detail="")


def test_signal_path_uses_hard_line_findings_not_paper_gate(tmp_path):
    """Site 1 (``_run_one_playbook``): the hard-line findings run
    and the paper gate is never invoked — the run completes without
    the double's AssertionError."""
    from test_reasoning import _PB, _sig, _verdict

    from goldenswing.live.hierarchy import TimeframeStack
    from goldenswing.playbooks.base import EngineContext

    runner = _mt5_runner(tmp_path)
    h1 = pd.DataFrame(
        {"open": [2000.0] * 60, "high": [2001.0] * 60,
         "low": [1999.0] * 60, "close": [2000.5] * 60,
         "volume": [100] * 60, "real_volume": [0] * 60,
         "spread": [30] * 60},
        index=pd.date_range("2026-01-01", periods=60, freq="h",
                            tz="UTC"))
    runner._stack = TimeframeStack.from_frames({"H1": h1})
    runner._last_tick = {"mid": 2000.0, "bid": 1999.8, "ask": 2000.2,
                         "time": pd.Timestamp(
                             "2026-01-05 10:00", tz="UTC"
                         ).to_pydatetime()}
    ctx = EngineContext(df=h1, states=[], years=0.0)
    runner._run_one_playbook(
        _PB(_sig()), sig_ctx=(ctx, _RaisingPaperGate()),
        frame=h1, t=59, verdict=_verdict(), stats={"signals": 0})
    # No AssertionError from the paper gate: the run reached a
    # decision record either way.
    assert runner.journal.records() != []


def test_qm_m5_path_uses_hard_line_check_not_paper_gate(tmp_path):
    """Site 2 (``_execute_qm_m5_candidate`` via ``_run_qm_m5``):
    the hard-line check runs and the paper gate is never invoked."""
    from types import SimpleNamespace

    from test_funnel_m5 import _flat_h1, _fresh_tick, _m5_fixture, _qm_runner

    runner = _qm_runner(tmp_path)
    runner._get_engine = lambda: _RaisingPaperGate()
    m5 = _m5_fixture()
    runner._stack = SimpleNamespace(
        frames={"H1": _flat_h1(30, 95.0), "M5": m5})
    runner._last_tick = _fresh_tick(m5)
    runner._run_qm_m5(m5, {})
    # No AssertionError from the paper gate: the run completed.
    assert runner.journal.records() != []
