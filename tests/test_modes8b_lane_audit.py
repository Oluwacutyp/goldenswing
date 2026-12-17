"""Modes8 slice B audit: paper/OANDA/sim degenerate + CoW.

Scratch only: in-memory executors/frames, no files, no network.
Paper fills must never book as a foreign/live instrument, a
replayed bar must never re-bank/re-time a position, the Exness
$12 stop-out is an ACCOUNT equity event (not per-position), and
every scope seam works under pandas Copy-on-Write.
"""
import copy

import pandas as pd
import pytest

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import ExnessPaperExecutor
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.risk import SymbolSpec
from goldenswing.feed.oanda import (
    OandaFeedConfig,
    normalize_oanda_candles,
    sanity_gate,
)
from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes.simulate import simulate_scalp


def _bar(idx, o, h, l, c, **kw):
    bar = {"index": idx, "time": kw.pop("time", None), "open": o,
           "high": h, "low": l, "close": c}
    bar.update(kw)
    return bar


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
                "stop_loss": 1990.0, "entry_ref": 2000.0,
                "targets": [2030.0], "atr": 10.0, "alert_id": "T1",
                "bar_index": 0}
    base.update(kw)
    return OrderRequest(**base)


def _ex_req(**kw):
    base = {"volume": 0.01, "entry_ref": 4000.0, "stop_loss": 3900.0,
                "targets": [], "atr": 0.0}
    base.update(kw)
    return _req(**base)


# ------------------------------------------- symbol identity
def test_foreign_symbol_never_books_paper():
    # symbol_spec() already refuses EURUSD, yet place_order
    # queued it, advance filled it at the GOLD bar, and the
    # close would journal foreign-symbol P&L into the book.
    ex = PaperExecutor(balance=10_000.0)
    res = ex.place_order(_req(symbol="EURUSD", alert_id="E1"))
    assert not res.ok
    assert ex.advance(_bar(1, 2000, 2005, 1995, 2002)) == []
    assert ex.positions() == []
    # Respelled gold that is not a broker suffix is foreign too.
    for sym in ("xauusd", "XAU_USD", "XAUUSDXYZ", "GOLD"):
        assert not PaperExecutor().place_order(
            _req(symbol=sym)).ok, sym
    # Imported pending/tracked foreign shapes are absent,
    # never relabelled gold.
    ex = PaperExecutor(balance=10_000.0)
    ex.import_state({"pending_orders": [[1, {
        "symbol": "EURUSD", "direction": 1, "volume": 0.1,
        "stop_loss": 1990.0, "entry_ref": 2000.0, "targets": [],
        "atr": 10.0, "alert_id": "E", "bar_index": 0}]]})
    assert ex.advance(_bar(1, 2000, 2005, 1995, 2002)) == []
    assert ex.positions() == []
    ex = PaperExecutor(balance=10_000.0)
    ex.place_order(_req())
    ex.advance(_bar(1, 2000, 2003, 1996, 2001))
    state = ex.export_state()
    state["tracked"]["1"]["symbol"] = "EURUSD"
    ex2 = PaperExecutor(balance=10_000.0)
    ex2.import_state(state)
    assert ex2.positions() == []


def test_gold_broker_suffix_normalizes_to_spec_book():
    # XAUUSDm is the owner's Exness spelling: it filled, but
    # last_close is keyed XAUUSD so floating equity never
    # moved and positions("XAUUSD") hid the position.
    ex = PaperExecutor(balance=10_000.0)
    assert ex.place_order(
        _req(symbol="XAUUSDm", targets=[])).ok
    ex.advance(_bar(1, 2000, 2003, 1996, 2001))
    assert [p.symbol for p in ex.positions()] == ["XAUUSD"]
    assert len(ex.positions("XAUUSDm")) == 1
    assert len(ex.positions("XAUUSD")) == 1
    assert ex.positions("EURUSD") == []
    assert ex.symbol_spec("XAUUSDm").name == "XAUUSD"
    with pytest.raises(KeyError):
        ex.symbol_spec("EURUSD")
    ex.advance(_bar(2, 2010, 2012, 2008, 2010))
    # entry 2000.225, 0.10 lots: +9.775 * $10 = +97.75 floating
    assert ex.account_state().equity == pytest.approx(10_097.75)
    # Imported last_close under the broker spelling is the
    # same book's close, not a foreign key to drop.
    state = ex.export_state()
    state["last_close"] = {"XAUUSDm": 2010.0}
    ex2 = PaperExecutor(balance=10_000.0)
    ex2.import_state(state)
    assert ex2.account_state().equity == pytest.approx(10_097.75)
    # A non-gold spec trades exactly its own symbol.
    eur = PaperExecutor(spec=SymbolSpec(
        name="EURUSD", tick_value=1.0, tick_size=0.01))
    assert eur.place_order(_req(symbol="EURUSD")).ok
    assert not PaperExecutor(spec=SymbolSpec(
        name="EURUSD", tick_value=1.0,
        tick_size=0.01)).place_order(_req()).ok


# ------------------------------------------- bar replay
def test_replayed_bar_never_rebanks_or_retimes():
    ex = PaperExecutor(balance=10_000.0)
    ex.place_order(_req())
    ex.advance(_bar(1, 2000, 2005, 1995, 2002))
    ev = ex.advance(_bar(2, 2002, 2031, 2000, 2028))
    assert [e["kind"] for e in ev] == ["partial"]
    balance = ex.account_state().balance
    # Same bar redelivered (cron/feed revision): the trail
    # set from this bar must not close on its own replay,
    # and the partial must not bank twice.
    assert ex.advance(_bar(2, 2002, 2031, 2000, 2028)) == []
    assert ex.account_state().balance == balance
    assert len(ex.positions()) == 1
    # A regressing bar is likewise absent for fills/banks.
    assert ex.advance(_bar(1, 2002, 2031, 2000, 2028)) == []
    assert ex.account_state().balance == balance
    # The next real bar still manages normally.
    ex.advance(_bar(3, 2025, 2026, 2010, 2015))
    assert ex.positions() == []
    assert len(ex.closed) == 1
    # Replaying one flat bar cannot manufacture a timeout.
    ex = PaperExecutor(balance=10_000.0)
    ex.place_order(_req(targets=[]))
    ex.advance(_bar(1, 2000, 2003, 1996, 2001))
    for _ in range(80):
        ex.advance(_bar(2, 2001, 2002, 2000, 2001))
    assert len(ex.positions()) == 1
    assert ex.closed == []


def test_replay_pending_survives_and_stop_still_protects():
    ex = PaperExecutor(balance=10_000.0)
    ex.place_order(_req(targets=[]))
    ex.advance(_bar(1, 2000, 2003, 1996, 2001))
    ticket = ex.place_order(_req(
        targets=[], alert_id="T2", bar_index=1)).ticket
    assert ticket is not None
    # Replay must not consume/fill the pending order.
    assert ex.advance(_bar(1, 2000, 2003, 1996, 2001)) == []
    assert len(ex.positions()) == 1
    ev = ex.advance(_bar(2, 2001, 2003, 2000, 2002))
    assert [e["kind"] for e in ev] == ["fill"]
    # A revised replay whose adverse extreme crosses the
    # stop still protects (stop-only), like a corrupt bar.
    ev = ex.advance(_bar(2, 2001, 2003, 1980, 1990))
    assert ex.positions() == []
    assert {e["kind"] for e in ev} == {"close"}
    assert all(r.reason == "stop" for r in ex.closed)
    # Manual close queued, then replay: not consumed.
    ex = PaperExecutor(balance=10_000.0)
    t = ex.place_order(_req(targets=[])).ticket
    ex.advance(_bar(1, 2000, 2003, 1996, 2001))
    assert ex.close_position(t).ok
    assert ex.advance(_bar(1, 2010, 2012, 2008, 2011)) == []
    assert len(ex.positions()) == 1
    ex.advance(_bar(2, 2010, 2012, 2008, 2011))
    assert ex.positions() == []
    assert ex.closed[0].reason == "manual"


def test_constant_index_increasing_time_is_next_bar():
    # Live-loop shape: t = len(closed)-1 on a trimmed buffer
    # is constant while bar timestamps increase.  Index alone
    # must not freeze the paper book; time is the identity.
    ex = PaperExecutor(balance=10_000.0)
    ex.place_order(_req(targets=[], bar_index=1498))
    ev = ex.advance(_bar(1499, 2000, 2003, 1996, 2001,
                         time="2026-01-01T01:00:00Z"))
    assert [e["kind"] for e in ev] == ["fill"]
    assert ex.advance(_bar(1499, 2001, 2002, 2000, 2001,
                           time="2026-01-01T02:00:00Z")) == []
    assert len(ex.positions()) == 1
    # Same timestamp redelivered is a replay even at a
    # higher positional index.
    ex.place_order(_req(targets=[], alert_id="T2",
                        bar_index=1499))
    assert ex.advance(_bar(1500, 2001, 2003, 2000, 2002,
                           time="2026-01-01T02:00:00Z")) == []
    assert len(ex.positions()) == 1
    ev = ex.advance(_bar(1499, 2001, 2003, 2000, 2002,
                         time="2026-01-01T03:00:00Z"))
    assert [e["kind"] for e in ev] == ["fill"]
    assert len(ex.positions()) == 2


def test_replay_cursor_persists_shifts_and_forgery_capped():
    ex = PaperExecutor(balance=10_000.0)
    ex.place_order(_req())
    ex.advance(_bar(1, 2000, 2005, 1995, 2002))
    ex.advance(_bar(2, 2002, 2031, 2000, 2028))   # partial bank
    state = ex.export_state()
    ex2 = PaperExecutor(balance=10_000.0)
    ex2.import_state(copy.deepcopy(state))
    bal = ex2.account_state().balance
    assert ex2.advance(_bar(2, 2002, 2031, 2000, 2028)) == []
    assert ex2.account_state().balance == bal
    # Old state without the cursor: derived from the book,
    # the fill bar still cannot replay-bank.
    old = copy.deepcopy(state)
    old.pop("last_bar_index", None)
    ex3 = PaperExecutor(balance=10_000.0)
    ex3.import_state(old)
    assert ex3.advance(_bar(1, 2002, 2031, 2000, 2028)) == []
    # A forged cursor at 1e9 must not halt the book forever.
    forged = copy.deepcopy(state)
    forged["last_bar_index"] = 10 ** 9
    ex4 = PaperExecutor(balance=10_000.0)
    ex4.import_state(forged)
    assert ex4.advance(_bar(3, 2025, 2026, 2010, 2015))
    # Buffer rebase shifts the cursor with every other index.
    ex = PaperExecutor(balance=10_000.0)
    ex.place_order(_req(targets=[]))
    ex.advance(_bar(10, 2000, 2003, 1996, 2001))
    ex.shift_bar_indices(-8)
    assert ex.advance(_bar(2, 2001, 2002, 2000, 2001)) == []
    ex.advance(_bar(3, 2001, 2002, 2000, 2001))
    assert len(ex.positions()) == 1


# ------------------------------------------- Exness stop-out
def test_exness_stop_out_is_account_level():
    # Two 0.01 longs on $12: per-position stop-out priced
    # each against the FULL balance, so equity sat at
    # -$8.20 with both positions live, then the second
    # closed at a fabricated level.  Account equity hits
    # $0 at 3994.2; both close there, balance floors $0.
    ex = ExnessPaperExecutor(balance=12.0)
    assert ex.place_order(_ex_req(alert_id="A")).ok
    assert ex.place_order(_ex_req(alert_id="B")).ok
    ex.advance(_bar(1, 4000, 4005, 3995, 4002))
    ev = ex.advance(_bar(2, 3995, 3996, 3989, 3990))
    assert ex.positions() == []
    assert [e["reason"] for e in ev] == ["stop_out_blowup"] * 2
    assert [e["price"] for e in ev] == pytest.approx(
        [3994.1, 3994.1])
    assert ex.account_state().balance == pytest.approx(0.0)
    assert sum(r.pnl_money for r in ex.closed) == \
        pytest.approx(-12.0)
    # Three longs: equity <= 0 well before any single
    # position's own stop-out level.
    ex = ExnessPaperExecutor(balance=12.0)
    for alert in "ABC":
        assert ex.place_order(_ex_req(alert_id=alert)).ok
    ex.advance(_bar(1, 4000, 4005, 3995, 4002))
    ex.advance(_bar(2, 3996, 3997, 3994, 3995))
    assert ex.positions() == []
    assert ex.account_state().balance == pytest.approx(0.0)
    assert ex.account_state().equity == pytest.approx(0.0)


def test_exness_hedged_book_not_liquidated_by_wide_bar():
    # Long+short 0.01: equity is ~$11.80 at EVERY price, yet
    # a wide bar liquidated both legs to $0 sequentially.
    ex = ExnessPaperExecutor(balance=12.0)
    assert ex.place_order(_ex_req(alert_id="L")).ok
    assert ex.place_order(_ex_req(
        direction=-1, stop_loss=4100.0, alert_id="S")).ok
    ex.advance(_bar(1, 4000, 4005, 3995, 4002))
    assert ex.account_state().equity == pytest.approx(11.8)
    ev = ex.advance(_bar(2, 4000, 4020, 3980, 4000))
    assert ev == []
    assert len(ex.positions()) == 2
    assert ex.account_state().balance == pytest.approx(12.0)
    assert ex.closed == []


# ------------------------------------------- import coherence
def test_import_duplicate_shape_and_aliasing():
    # Place-order dedups an empty-alert identical shape as
    # ONE exposure; import filled it twice.
    order = {"symbol": "XAUUSD", "direction": 1, "volume": 0.1,
                 "stop_loss": 1990.0, "entry_ref": 2000.0, "targets": [],
                 "atr": 10.0, "alert_id": "", "bar_index": 0}
    ex = PaperExecutor(balance=10_000.0)
    ex.import_state({"pending_orders": [[1, dict(order)],
                                       [2, dict(order)]]})
    ev = ex.advance(_bar(1, 2000, 2005, 1995, 2002))
    assert [e["kind"] for e in ev] == ["fill"]
    assert len(ex.positions()) == 1
    # Same shape against an already-open empty-alert book.
    state = ex.export_state()
    state["pending_orders"] = [[9, dict(order)]]
    ex2 = PaperExecutor(balance=10_000.0)
    ex2.import_state(state)
    assert ex2.advance(_bar(2, 2001, 2003, 2000, 2002)) == []
    assert len(ex2.positions()) == 1
    # Imported targets are copied: mutating the caller's
    # list after import cannot re-plan the partial bank.
    raw = {"pending_orders": [[1, dict(
        order, targets=[2030.0], alert_id="A")]]}
    ex = PaperExecutor(balance=10_000.0)
    ex.import_state(raw)
    raw["pending_orders"][0][1]["targets"][0] = 2015.0
    ex.advance(_bar(1, 2000, 2005, 1995, 2002))
    ev = ex.advance(_bar(2, 2002, 2020, 2000, 2018))
    assert [e for e in ev if e["kind"] == "partial"] == []
    assert ex.account_state().balance == pytest.approx(10_000.0)


# ------------------------------------------- degenerate volume
def test_corrupt_volume_bar_is_absent_but_protects():
    for vol in (float("nan"), -1, 1.5, "10", float("inf")):
        ex = PaperExecutor(balance=10_000.0)
        ex.place_order(_req(targets=[]))
        assert ex.advance(_bar(
            1, 2000, 2005, 1995, 2002, volume=vol)) == [], vol
        assert ex.positions() == []
        # Pending survives; the next sound bar fills it.
        ev = ex.advance(_bar(2, 2000, 2005, 1995, 2002,
                             volume=100))
        assert [e["kind"] for e in ev] == ["fill"], vol
    # Zero volume is a real (quiet) bar, not corrupt.
    ex = PaperExecutor(balance=10_000.0)
    ex.place_order(_req(targets=[]))
    assert ex.advance(_bar(1, 2000, 2005, 1995, 2002,
                           volume=0))[0]["kind"] == "fill"
    # Corrupt volume never vetoes the stop.
    ev = ex.advance(_bar(2, 2001, 2002, 1980, 1990,
                         volume=float("nan")))
    assert ex.positions() == []
    assert ev and ev[0]["reason"] == "stop"


def _scalp_frame(volume=100.0, n=20):
    idx = pd.date_range("2026-01-01", periods=n, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": 4000.0, "high": 4010.0, "low": 3995.0,
         "close": 4005.0, "volume": volume}, index=idx), idx


def _scalp_sig(idx):
    return GoldenSignal(
        index=0, timestamp=idx[0], direction=1, score=80.0,
        kind="continuation", factors=[],
        entry_zone=(3995.0, 4005.0), entry_ref=4000.0,
        invalidation=3990.0, targets=[4030.0], atr=10.0)


def test_scalp_corrupt_volume_in_walk_refused():
    df, idx = _scalp_frame()
    assert simulate_scalp(df, _scalp_sig(idx)) is not None
    for vol in (float("nan"), -5.0, 1.5, float("inf")):
        bad, _ = _scalp_frame(volume=vol)
        assert simulate_scalp(bad, _scalp_sig(idx)) is None, vol
    # Corrupt volume AFTER the horizon decides nothing.
    df, idx = _scalp_frame()
    df.loc[df.index[15], "volume"] = float("nan")
    assert simulate_scalp(df, _scalp_sig(idx)) is not None
    # No volume column at all stays honest (OHLC contract).
    df, idx = _scalp_frame()
    assert simulate_scalp(
        df.drop(columns=["volume"]), _scalp_sig(idx)) is not None


# ------------------------------------------- OANDA identity
def test_oanda_candle_foreign_or_halted_keys_absent():
    def candle(**kw):
        c = {"time": "2026-01-01T00:00:00Z", "complete": True,
             "volume": 10,
             "mid": {"o": "4000", "h": "4005", "l": "3995",
                     "c": "4001"}}
        c.update(kw)
        return {"candles": [c]}

    assert len(normalize_oanda_candles(candle())) == 1
    assert len(normalize_oanda_candles(candle(
        instrument="XAU_USD", tradeable=True))) == 1
    for kw in ({"instrument": "EUR_USD"},
               {"symbol": "EUR_USD"},
               {"tradeable": False},
               {"tradeable": "false"},
               {"instrument": "xau_usd"}):
        assert len(normalize_oanda_candles(
            candle(**kw))) == 0, kw


# ------------------------------------------- CoW rehearsal
def test_scope_modules_under_copy_on_write():
    with pd.option_context("mode.copy_on_write", True):
        idx = pd.date_range("2026-01-01", periods=20,
                            freq="h", tz="UTC")
        df = pd.DataFrame(
            {"open": 4000.0, "high": 4005.0, "low": 3995.0,
             "close": 4001.0, "volume": 100.0}, index=idx)
        df.loc[df.index[5], "open"] = float("nan")
        before = df.copy(deep=True)
        clean, rejected, _ = sanity_gate(
            df, None, OandaFeedConfig())
        assert rejected == 1 and len(clean) == 19
        assert df.equals(before)      # caller frame untouched
        # Divergent duplicate stamp under CoW (bad[i]=True leg).
        dup = pd.concat([before.iloc[:5], before.iloc[:1]])
        dup.loc[dup.index[0], "close"] = 4001.0
        out, rej, _ = sanity_gate(dup, None, OandaFeedConfig())
        assert len(out) == 5 and rej == 0
        norm = normalize_oanda_candles({"candles": [{
            "time": "2026-01-01T00:00:00Z", "complete": True,
            "volume": 10,
            "mid": {"o": "4000", "h": "4005", "l": "3995",
                    "c": "4001"}}]})
        assert len(norm) == 1
        # Scalp sim + paper/exness pumps fed from frame rows.
        sdf, sidx = _scalp_frame()
        sbefore = sdf.copy(deep=True)
        assert simulate_scalp(sdf, _scalp_sig(sidx)) is not None
        assert sdf.equals(sbefore)
        ex = PaperExecutor(balance=10_000.0)
        ex.place_order(_req(targets=[], entry_ref=4000.0,
                            stop_loss=3990.0))
        for t in range(3):
            row = sdf.iloc[t]
            ex.advance(_bar(t + 1, float(row["open"]),
                            float(row["high"]),
                            float(row["low"]),
                            float(row["close"]),
                            volume=float(row["volume"])))
        assert len(ex.positions()) == 1
        exx = ExnessPaperExecutor(balance=12.0)
        assert exx.place_order(_ex_req(alert_id="C")).ok
        exx.advance(_bar(1, 4000, 4005, 3995, 4002, volume=10))
        assert len(exx.positions()) == 1


def test_registry_still_139():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_REGISTRY,
    )
    assert len(PLAYBOOK_REGISTRY) == 139
