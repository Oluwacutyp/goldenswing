"""data13 slice B audit: backtest simulator/metrics/book.

Fresh shapes beyond rounds 1-12: trades declared still open (or
labelled with a result/win flag contradicting their sign) booked
as closed outcomes, twin alias fields (currency beside ccy,
instrument beside symbol, an honest stamp beside a future or
out-of-order exit stamp) where only the first declaration was
judged, declared price geometry minting R/PnL the entry/exit/
stop/target never printed (r_net above r_gross, a long booked
+2R through a falling exit, stop/target on the wrong side),
epsilon/negative risk and lot dress, fill fractions above one,
forged direction/session/killzone/regime vocabulary pooling
into totals no slice can partition, and one declared trade id
listed under two signal identities counting twice.  Honest
composed rows still measure, and 1.4999999R never prints 1.50.
"""
from __future__ import annotations

from goldenswing.backtest import exness12, mtf12
from goldenswing.backtest.family_measurement import summarize_family


def _t(**kw):
    row = {"signal_index": 0, "entry_index": 1, "exit_index": 2,
           "r_net": 2.0}
    row.update(kw)
    return row


def _d(**kw):
    row = {"signal_index": 0, "entry_index": 1, "exit_index": 2,
           "pnl_net": 5.0}
    row.update(kw)
    return row


def _n(row):
    return mtf12._summarize([row], 0.12)["total_trades"]


# ------------------------------------------- open / result-label dress
def test_open_and_result_label_dress_never_books_closed():
    for kw in ({"status": "open"}, {"status": "pending"},
               {"state": "active"}, {"closed": False},
               {"is_open": True},
               {"result": "loss"}, {"outcome": "losing"},
               {"win": False}, {"is_win": False},
               {"result": "win", "r_net": -1.0},
               {"is_win": True, "r_net": -1.0},
               {"direction": 0}, {"direction": 2},
               {"direction": "long"}, {"session": "Moon"},
               {"killzone": "Moon"}, {"regime": "moon"}):
        assert _n(_t(**kw)) == 0, kw
    assert exness12._summarize_dollar(
        [_d(status="open")])["total_trades"] == 0
    # Honest declarations still measure.
    assert _n(_t(status="closed", result="win", is_win=True,
                 direction=1, session="Asia",
                 killzone="Asia", regime="trend")) == 1
    assert _n(_t(r_net=-1.0, result="loss", is_win=False,
                 direction=-1, session="unknown",
                 regime="unknown")) == 1


# ------------------------------------------------------- twin aliases
def test_twin_alias_fields_all_judged():
    for kw in ({"currency": "USD", "ccy": "EUR"},
               {"ccy": "USD", "currency": "EUR"},
               {"instrument": "XAUUSD", "symbol": "EURUSD"},
               {"symbol": "XAUUSD", "ticker": "BTCUSD"},
               {"timestamp": "2024-01-01T00:00:00+00:00",
                "exit_time": "2099-01-01T00:00:00+00:00"},
               {"entry_time": "2024-06-01T00:00:00+00:00",
                "exit_time": "2024-01-01T00:00:00+00:00"},
               {"entry_timestamp": "2024-06-01T00:00:00+00:00",
                "exit_timestamp": "2024-01-01T00:00:00+00:00"},
               {"signal_time": "2024-06-01T00:00:00+00:00",
                "entry_time": "2024-01-01T00:00:00+00:00"}):
        assert _n(_t(**kw)) == 0, kw
    assert exness12._summarize_dollar(
        [_d(currency="USD", ccy="EUR")])["total_trades"] == 0
    assert _n(_t(currency="USD", ccy="USD",
                 instrument="XAUUSD", symbol="XAUUSD",
                 signal_time="2024-01-01T00:00:00+00:00",
                 entry_time="2024-01-01T01:00:00+00:00",
                 exit_time="2024-01-01T02:00:00+00:00")) == 1


# ---------------------------------------------- price-geometry minting
def test_declared_geometry_never_mints_r_or_pnl():
    for kw in ({"r_gross": 0.5},                      # net > gross
               {"pnl_net": -50.0},                    # twin sign
               {"direction": 1, "entry": 4000.0,
                "exit_price": 3900.0},                # long, fell
               {"direction": -1, "entry": 4000.0,
                "exit_price": 4100.0},                # short, rose
               {"direction": 1, "entry": 4000.0, "stop": 4100.0,
                "target": 4200.0, "exit_price": 4200.0},
               {"direction": 1, "entry": 4000.0, "stop": 3900.0,
                "target": 3950.0, "exit_price": 3950.0},
               {"direction": 1, "entry": 4000.0, "stop": 3990.0,
                "exit_price": 4005.0},                # gross 0.5R
               {"risk": 0.0}, {"risk": -5.0}, {"risk": 1e-9},
               {"stop_dist": 0.0}, {"lot_oz": 0.0},
               {"lot": -1.0}, {"volume": 0.0},
               {"fill_fraction": 2.0}, {"fill_fraction": 0.0},
               {"hold_bars": 999}):
        assert _n(_t(**kw)) == 0, kw
    for kw in ({"direction": 1, "entry": 4000.0,
                "exit_price": 3900.0},
               {"direction": 1, "entry": 4000.0,
                "exit_price": 4001.0, "lot_oz": 1.0},
               {"r_net": -2.0}, {"lot_oz": 0.0}):
        assert exness12._summarize_dollar(
            [_d(**kw)])["total_trades"] == 0, kw
    # Honest geometry: gross 2R, costs shave net to 1.9R.
    honest = _t(direction=1, entry=4000.0, stop=3990.0,
                target=4020.0, exit_price=4020.0,
                r_gross=2.0, r_net=1.9, hold_bars=2)
    assert _n(honest) == 1
    assert exness12._summarize_dollar([_d(
        direction=1, entry=4000.0, stop=3990.0, target=4020.0,
        exit_price=4006.0, lot_oz=1.0)])["total_trades"] == 1


# ------------------------------------------------ duplicate trade ids
def test_duplicate_trade_id_counts_once_or_neither():
    a = _t(trade_id="abc")
    b = {"signal_index": 10, "entry_index": 11, "exit_index": 12,
         "r_net": 2.0, "trade_id": "abc"}
    assert mtf12._summarize([a, b], 0.12)["total_trades"] == 1
    clash = dict(b, r_net=-1.0)
    assert mtf12._summarize([a, clash], 0.12)["total_trades"] == 0
    for key in ("id", "ticket", "order_id"):
        rows = [_t(**{key: 7}), dict(b, **{key: 7})]
        rows[1].pop("trade_id")
        assert mtf12._summarize(rows, 0.12)["total_trades"] == 1
    d_a, d_b = _d(trade_id="x"), dict(b, pnl_net=5.0, trade_id="x")
    d_b.pop("r_net")
    assert exness12._summarize_dollar(
        [d_a, d_b])["total_trades"] == 1
    # Distinct ids are distinct trades.
    assert mtf12._summarize(
        [_t(trade_id="a"), dict(b, trade_id="b")],
        0.12)["total_trades"] == 2


# ------------------------------------------------------------ family
_FAM = {"playbook": "x", "signal_index": 0, "entry_index": 1,
        "exit_index": 2, "exit_reason": "target", "risk": 10.0,
        "mfe_r": 2.0, "mae_r": 0.5, "realized_r": 2.0,
        "potential_r": 2.0, "tp1_reached": True,
        "tp2_reached": False}


def test_family_open_foreign_future_and_dup_id():
    for kw in ({"status": "open"}, {"closed": False},
               {"result": "loss"}, {"currency": "EUR"},
               {"currency": "USD", "ccy": "EUR"},
               {"instrument": "EURUSD"},
               {"timestamp": "2099-01-01T00:00:00+00:00"},
               {"hold_bars": 999}):
        assert summarize_family([dict(_FAM, **kw)])["n"] == 0, kw
    dup = dict(_FAM, signal_index=10, entry_index=11,
               exit_index=12, trade_id="a")
    assert summarize_family(
        [dict(_FAM, trade_id="a"), dup])["n"] == 1
    assert summarize_family([dict(_FAM, status="closed",
                                  currency="USD",
                                  hold_bars=2)])["n"] == 1


# ------------------------------------------------- honest composed book
def test_honest_book_and_boundary_render():
    rows = [_t(direction=1, exit_reason="target", session="Asia",
               regime="trend", status="closed"),
            {"signal_index": 2, "entry_index": 3, "exit_index": 4,
             "r_net": -1.0, "direction": -1,
             "exit_reason": "stop", "session": "NY",
             "regime": "range", "result": "loss"}]
    s = mtf12._summarize(rows, 0.12)
    assert s["total_trades"] == 2 and s["total_R"] == 1.0
    mtf12._check_summary(s, 0.12)
    hair = mtf12._summarize([_t(r_net=1.4999999)], 0.12)
    row = mtf12._row("ALL", hair)
    assert "+1.50 |" not in row and "+1.500 |" not in row
    d = exness12._summarize_dollar([_d(pnl_net=1.4999999)])
    assert "$+1.50 |" not in exness12._row_dollar("ALL", d)
