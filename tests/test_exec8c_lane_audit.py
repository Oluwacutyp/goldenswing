"""Exec round8 slice C: runner dispatch + startup gate + demo.

Fresh angles beyond prior rounds (halt/demo/pause re-checked at
send, TAKE after dispatch, unknown-outcome booking): demo
authority respellings BESIDE an exact demo row at startup, a
send with NO proven-demo account read at all (missing /
non-callable / mode-less reads placed), junk-truthy market_open
replies, staged-confirm arg aliasing + evil-str action equality,
corrupt-but-present startup frames reading as a recoverable
feed gap, and the owner 2026-12-17 CoW read-only rehearsal on
the runner/startup paths.  Probes were red on base 7843d42.
"""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.executor import OrderRequest, OrderResult
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
    _account_snapshot,
    _is_proven_demo,
    _warm_frame_problem,
)
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.startup_gate import run_startup_gate

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)  # Wed
MAGIC = 260101


class _Exec:
    """Strict fake: records every send, proves nothing itself."""

    def __init__(self, positions=()):
        self.orders = []
        self._positions = list(positions)

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def place_order(self, request):
        self.orders.append(request)
        return OrderResult(True, ticket=9001,
                           price=request.entry_ref or 2000.0,
                           volume=request.volume, retcode=10009)


def _runner(tmp_path, feed=None, executor=None):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    if feed is None:
        feed = NS(account_state=lambda: {
            "equity": 10000.0, "balance": 10000.0,
            "free_margin": 10000.0, "trade_mode": 0},
            order_margin=lambda **k: 1.0)
    runner = MT5Runner(cfg, feed=feed,
                       executor=executor or _Exec())
    runner.journal.log_note = lambda *a, **k: None
    runner._send_alert = lambda *a, **k: None
    return runner


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.04,
            "stop_loss": 1990.0, "entry_ref": 2000.0,
            "take_profit": 2020.0, "targets": [2030.0],
            "atr": 5.0, "alert_id": "MT5-fvg_midline-1",
            "magic": MAGIC}
    base.update(kw)
    return OrderRequest(**base)


def _frame(last_open, freq, close=2000.0, periods=5):
    idx = pd.date_range(end=last_open, periods=periods,
                        freq=freq, tz="UTC")
    return pd.DataFrame({"close": [close] * periods}, index=idx)


def _fresh_frames():
    return {"H1": _frame("2026-12-16 11:00", "h"),
            "H4": _frame("2026-12-16 08:00", "4h"),
            "D1": _frame("2026-12-15 00:00", "D")}


def _gate(tmp_path, frames, executor=None):
    journal = tmp_path / "j.jsonl"
    if not journal.exists():
        journal.write_text("")
    return run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=MAGIC,
        executor=executor or _Exec(), frames=frames, now=NOW)


# ------------------------------------------------------ demo authority
def test_demo_respelled_beside_exact_never_proves_demo():
    assert _is_proven_demo({"trade_mode": 0}) is True
    for twin in ("Trade_Mode", "trade-mode", "trade mode",
                 "trademode", b"trade_mode", "trade_mode\u200b",
                 "tr\u0430de_mode"):
        acct = {"trade_mode": 0, twin: 2}
        assert _is_proven_demo(acct) is False, twin
    assert _is_proven_demo({"trade_mode": 2}) is False
    assert _is_proven_demo({"Trade_Mode": 0}) is False
    assert _is_proven_demo(None) is False


def test_account_snapshot_reads_stored_rows_once():
    class LyingDict(dict):
        def get(self, key, default=None):
            return 0 if key == "trade_mode" else default

    acct = LyingDict(trade_mode=2, equity=8000.0)
    snap = _account_snapshot(acct)
    assert snap == {"trade_mode": 2, "equity": 8000.0}
    acct["trade_mode"] = 0  # later mutation cannot rewrite it
    assert snap["trade_mode"] == 2
    assert _account_snapshot("junk") is None
    assert _account_snapshot(None) is None


def test_send_without_proven_demo_read_refuses(tmp_path):
    # No account read anywhere: startup proof is stale authority.
    r = _runner(tmp_path, feed=NS())
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and res.reason_code == "path.demo_gate"
    assert r.executor.orders == []
    # Non-callable account_state is unreadable, not "no report".
    r = _runner(tmp_path, feed=NS(account_state={"trade_mode": 0}))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    # A dict read with no trade_mode row is unknown, not demo.
    r = _runner(tmp_path, feed=NS(
        account_state=lambda: {"equity": 10000.0}))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    # Executor object read with no trade_mode attribute: unknown.
    ex = _Exec()
    ex.account_state = lambda: NS(balance=10000.0)
    r = _runner(tmp_path, executor=ex)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_send_demo_flip_between_gate_and_send_refuses(tmp_path):
    state = {"trade_mode": 0, "equity": 10000.0}
    r = _runner(tmp_path, feed=NS(account_state=lambda: state))
    assert _is_proven_demo(state) is True     # startup gate read
    state["trade_mode"] = 2                   # account flipped
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and res.reason_code == "path.demo_gate"
    assert r.executor.orders == []
    state["trade_mode"] = 0                   # honest demo places
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# ---------------------------------------------------------- market open
def test_market_open_junk_truthy_never_opens(tmp_path):
    r = _runner(tmp_path)
    r._evaluation_now = lambda: pd.Timestamp(
        "2026-12-16 12:00", tz="UTC")
    for junk in ("ok", (1, ""), ("false", ""), ([True], ""),
                 (True, 123), True, [True, ""]):
        r.feed = NS(market_open=lambda v=junk: v)
        ok, reason = r._market_open()
        assert ok is False and reason, junk
    r.feed = NS(market_open=lambda: (True, ""))
    assert r._market_open() == (True, "")
    r.feed = NS(market_open=lambda: (False, "holiday"))
    assert r._market_open() == (False, "holiday")
    r.feed = NS()  # legacy feed, no claim: unchanged
    assert r._market_open() == (True, "")


# ----------------------------------------------------- staged confirm
def test_staged_arg_mutation_never_executes_mutated(tmp_path):
    r = _runner(tmp_path)
    arg = {"field": "max_layers", "value": 1}
    token = r.request_confirm("set", arg)
    arg["value"] = 3  # shared dict mutated after staging
    ok, _text = r.confirm_pending(token)
    assert ok is True
    assert r.cfg.layer_max_layers == 1  # the staged value, not 3
    # Duplicate confirm replay acts zero more times.
    token = r.request_confirm("pause")
    assert r.confirm_pending(token)[0] is True
    assert r.cfg.paused is True
    ok, text = r.confirm_pending(token)
    assert ok is False and "expired" in text


def test_staged_action_evil_str_never_stages(tmp_path):
    class EvilStr(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash(str(self))

    r = _runner(tmp_path)
    with pytest.raises(ValueError):
        r.request_confirm(EvilStr("junk"))
    assert r.cfg.paused is False
    # A staged row tampered to a respelled action never executes.
    token = r.request_confirm("pause")
    r._confirm_tokens[token]["action"] = EvilStr("junk")
    ok, _text = r.confirm_pending(token)
    assert ok is False and r.cfg.paused is False


# -------------------------------------------------------- startup gate
def test_gate_corrupt_present_frames_block_not_gap(tmp_path):
    for label, frames in (
            ("junk H4", {**_fresh_frames(), "H4": "junk"}),
            ("junk D1", {**_fresh_frames(), "D1": 12345}),
            ("future H4", {**_fresh_frames(),
                           "H4": _frame("2027-01-15 08:00", "4h")}),
            ("future D1", {**_fresh_frames(),
                           "D1": _frame("2027-01-15 00:00", "D")}),
            ("negative H1 close",
             {**_fresh_frames(),
              "H1": _frame("2026-12-16 11:00", "h", close=-5.0)}),
            ("respelled key", {"h4": _fresh_frames()["H4"]}),
            ("range index H4",
             {**_fresh_frames(),
              "H4": pd.DataFrame({"close": [2000.0] * 5})})):
        verdict = _gate(tmp_path, frames)
        assert verdict.ready is False, label
        assert verdict.block_reason, label
        assert "BLOCKED" in verdict.headline, label


def test_gate_stale_real_frames_still_gap_pass(tmp_path):
    # Honest stale history is the pinned recoverable gap, and an
    # empty/missing clock recovers on first close: entries open.
    frames = _fresh_frames()
    frames["H4"] = _frame("2026-12-13 08:00", "4h")
    frames["D1"] = _frame("2026-12-12 00:00", "D")
    verdict = _gate(tmp_path, frames)
    assert verdict.ready is True
    assert "FEED GAP" in verdict.headline
    verdict = _gate(tmp_path, {})
    assert verdict.ready is True


# ------------------------------------------------------------- CoW
def test_readonly_cow_frames_rehearse_clean(tmp_path):
    """Owner 2026-12-17: read-only to_numpy() under pandas CoW
    killed startup.  Runner/startup paths must read, never
    write in place, and leave the frame byte-identical."""
    with pd.option_context("mode.copy_on_write", True):
        idx = pd.date_range(end="2026-12-16 11:00", periods=150,
                            freq="h", tz="UTC")
        arr = np.full((150, 4), 2000.0)
        arr.flags.writeable = False
        h1 = pd.DataFrame(
            arr, columns=["open", "high", "low", "close"],
            index=idx)
        assert not h1["close"].to_numpy().flags.writeable
        assert _warm_frame_problem(h1, "H1") is None
        frames = {"H1": h1,
                  "H4": _frame("2026-12-16 08:00", "4h"),
                  "D1": _frame("2026-12-15 00:00", "D")}
        for tf in ("H4", "D1"):
            col = frames[tf]["close"].to_numpy()
            col.flags.writeable = False
        verdict = _gate(tmp_path, frames)
        assert verdict.ready is True, verdict.headline
        assert (h1.to_numpy() == 2000.0).all()
        assert not h1["close"].to_numpy().flags.writeable


# ---------------------------------------------------------- composed
def test_composed_startup_qualified_one_order_real_zero(tmp_path):
    """Startup gate pass -> qualified candidate -> exactly one
    order; real/unknown account at send -> zero sends."""
    r = _runner(tmp_path)
    verdict = _gate(tmp_path, _fresh_frames(),
                    executor=r.executor)
    assert verdict.ready is True
    r._startup_gate_block = verdict.block_reason
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1
    # Account flips real: zero further sends, named refusal.
    r.feed = NS(account_state=lambda: {"trade_mode": 2})
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and res.reason_code == "path.demo_gate"
    assert len(r.executor.orders) == 1
    # Account read vanishes entirely: still zero.
    r.feed = NS()
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and len(r.executor.orders) == 1
