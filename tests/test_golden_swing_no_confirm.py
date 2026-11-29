"""Survey 4.2: the Golden Swing Confirm ceremony is gone.

A Golden Swing base order (D1/W1/MN1 EMA biases all agreeing) used to
be staged for a human Confirm tap with a 300s timeout; the order waited
up to 5 minutes and on timeout fired only after a revalidation that
could refuse a flipped setup.  The system was ordered to go live
directly with no gating, so the gate is removed, not disabled: a
Golden Swing order places immediately through the normal order path,
exactly like any other base order.  The ``golden_swing`` alignment
flag itself stays — it is a measurement, and the margin shield still
reads it.  The Telegram control Confirm handshake (pause / resume /
trim / cancel pending / /set) is a different mechanism and stays.
Against fake MT5 + fake executor — no real MT5, no real money."""
from pathlib import Path
from types import SimpleNamespace

from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderResult, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.hierarchy import TimeframeStack
from goldenswing.live.macrotrend import MacroTrendResult


class FakeExecutor:
    def __init__(self):
        self.orders: list[dict] = []
        self._ticket = 9000
        self._positions: list[Position] = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def place_order(self, request):
        self._ticket += 1
        self.orders.append({"ticket": self._ticket,
                            "volume": request.volume})
        self._positions.append(Position(
            ticket=self._ticket, symbol=request.symbol,
            direction=request.direction, volume=request.volume,
            entry_price=request.entry_ref, sl=request.stop_loss,
            tp=request.take_profit, magic=request.magic,
            alert_id=request.alert_id))
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref,
                           volume=request.volume)

    def modify_sl(self, ticket, sl, tp=None):
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        self._positions = [p for p in self._positions
                           if p.ticket != ticket]
        return OrderResult(True, ticket=ticket)


class FakeSender:
    """Captures sends; accepts the reply_markup the confirm path
    passes (legacy senders without it get the TypeError fallback)."""

    def __init__(self):
        self.texts: list[tuple] = []
        self.photos: list = []

    def send_text(self, text, reply_markup=None):
        self.texts.append((text, reply_markup))
        return SimpleNamespace(delivered=True, detail="sent")

    def send_photo(self, png, caption):
        self.photos.append((png, caption))
        return SimpleNamespace(delivered=True, detail="sent")


def _runner(tmp_path, *, feed=None, executor=None, senders=None,
            **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        # News pause OFF: the order path's news check reads the
        # REAL wall-clock calendar — these tests must not fail on
        # a real news day (e.g. PPI).  The pause itself is covered
        # by test_news_calendar.py.
        news_pause_enabled=False,
        **cfg_kw)
    return MT5Runner(cfg, feed=feed, executor=executor, senders=senders)


def _sig(**kw):
    base = {"direction": 1, "score": 80.0, "entry_ref": 2000.0,
            "invalidation": 1990.0, "targets": [2030.0], "atr": 10.0,
            "index": 100, "factors": []}
    base.update(kw)
    return SimpleNamespace(**base)


def _pb(name="fvg_midline"):
    return SimpleNamespace(name=name)


def _golden():
    return MacroTrendResult(
        d1_ema=1, w1_ema=1, mn1_ema=1,
        d1_structure=1, w1_structure=1, mn1_structure=1,
        alignment_level=1.5, alignment_label="Golden_Swing",
        golden_swing=True, conflict=False, structure_confirms=True)


def _ready_runner(tmp_path, **cfg_kw):
    """Runner with feed + stack + live setup, ready to place."""
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    runner = _runner(tmp_path, feed=feed, executor=FakeExecutor(),
                     senders=[FakeSender()], **cfg_kw)
    runner._stack = TimeframeStack.from_frames(feed.warm_start_all())
    runner._live_setup = {"direction": 1}
    # Pinned Wednesday tick: with no tick the order path falls back
    # to the wall clock, so these tests fail on Fridays after
    # 20:00 UTC (Friday-close gate).
    runner._last_tick = {"mid": 2000.0, "bid": 1999.8, "ask": 2000.2,
                         "time": "2026-10-14 08:00:00"}
    return runner


def _run_one(runner, *, golden: bool):
    runner._alignment = _golden() if golden else MacroTrendResult()
    # The market-open check is pinned (as in
    # test_dynamic_lots_are_not_alignment_multiplied): the order
    # path reads the wall clock, so these tests would fail on a
    # weekend otherwise.
    runner._market_open = lambda: (True, "open")
    sig = _sig()
    pb = _pb()
    pb.live_signal = lambda states, t, h1: [sig]
    # Survey finding 3.1: the live path calls the hard-line seam,
    # never the paper-only gate — this double exposes it.
    engine = SimpleNamespace(
        hard_line_findings=lambda *a, **k: [
            {"check": "hard_line", "ok": True, "reason": "",
             "group": "hard_lines"}],
        hard_line_check=lambda *a, **k: (True, ""),
        score_live_signal=lambda *a, **k: (80.0, []))
    verdict = {"bias_d1": 1, "bias_h4": 1, "trigger": "t",
               "entry_clock": "M15", "amd_phase": None,
               "qm": {"status": None}, "volume": {}}
    stats: dict = {"gated": 0, "signals": 0}
    h1 = runner._stack.frames["H1"]
    runner._run_one_playbook(pb, sig_ctx=(SimpleNamespace(states=None),
                                          engine),
                             frame=h1, t=len(h1) - 1, verdict=verdict,
                             stats=stats)


# ------------------------------------------------------- the fix itself
def test_golden_swing_order_places_immediately(tmp_path):
    # Survey 4.2: no staging, no 5-minute wait, no tap.  The order
    # places on the tick the system decides, through the normal
    # order path — and no Confirm alert ever goes out.
    runner = _ready_runner(tmp_path, manipulation_filter=False)
    _run_one(runner, golden=True)
    assert len(runner.executor.orders) == 1
    journal = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "staged_confirm" not in journal
    assert not any("GOLDEN SWING" in text
                   for text, _markup in runner.senders[0].texts)


def test_golden_swing_order_matches_neutral_volume(tmp_path):
    # The order goes through _place_live_order exactly like a
    # neutral-alignment order: same risk-sized volume, no ceremony
    # surcharge or discount.
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    plain = _ready_runner(plain_dir, manipulation_filter=False)
    _run_one(plain, golden=False)
    assert len(plain.executor.orders) == 1
    golden_dir = tmp_path / "golden"
    golden_dir.mkdir()
    golden = _ready_runner(golden_dir, manipulation_filter=False)
    _run_one(golden, golden=True)
    assert len(golden.executor.orders) == 1
    assert (golden.executor.orders[0]["volume"]
            == plain.executor.orders[0]["volume"])


def test_confirm_machinery_is_gone(tmp_path):
    # Removed, not disabled: the staging path, the fire-on-tap
    # path, the timeout sweep, the Close-Rule drop, the payload
    # dict, and the three config knobs are all gone.
    runner = _ready_runner(tmp_path)
    for name in ("_stage_order_confirm", "_execute_order_confirm",
                 "_sweep_order_confirms", "_drop_staged_confirm",
                 "_order_confirms"):
        assert not hasattr(runner, name), name
    for name in ("golden_swing_confirm_enabled",
                 "golden_swing_confirm_timeout_sec",
                 "golden_swing_confirm_timeout_action"):
        assert not hasattr(runner.cfg, name), name


def test_no_golden_swing_confirm_text_in_runner():
    # Static: no trace of the gate survives in the runner source —
    # not the flag, not the env vars, not the staging names.
    src = (Path(__file__).resolve().parents[1]
           / "goldenswing" / "execution" / "mt5_runner.py").read_text()
    for needle in ("golden_swing_confirm", "GS_GOLDEN_SWING_CONFIRM",
                   "_stage_order_confirm", "_execute_order_confirm",
                   "_sweep_order_confirms", "_drop_staged_confirm",
                   "_order_confirms", "staged_confirm"):
        assert needle not in src, needle


# ------------------------------------------------- what stays (controls)
def test_golden_swing_flag_still_measured(tmp_path):
    # The alignment flag is a measurement, not the gate: it still
    # computes, and the margin shield still reads it.
    runner = _ready_runner(tmp_path)
    runner._refresh_alignment()
    # FakeMT5 bars rise on every TF -> all three EMA biases +1.
    assert runner._alignment.golden_swing is True
    assert "Golden_Swing" in runner.alignment_line()


def test_control_confirm_handshake_untouched(tmp_path):
    # The Telegram control handshake (pause / resume / trim /
    # cancel pending / /set) is a different mechanism from the
    # order gate and stays: a control token still acts on Confirm,
    # is single-use, and cancels cleanly.
    runner = _ready_runner(tmp_path)
    token = runner.request_confirm("pause")
    ok, text = runner.confirm_pending(token, {})
    assert ok is True
    assert "PAUSED" in text
    assert runner.cfg.paused is True
    ok2, text2 = runner.confirm_pending(token, {})
    assert ok2 is False
    assert "expired" in text2
    token2 = runner.request_confirm("trim")
    assert runner.cancel_confirm(token2) == "cancelled — nothing changed"
    assert runner._confirm_tokens == {}
