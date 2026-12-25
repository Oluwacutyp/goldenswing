"""Auction lane audit: degenerate inputs / lookahead.

Corrupt geometry is absent, never a level; an unsorted
clock never lets a developing-value read see a bar
timestamped after the read bar.
"""
import math
import pandas as pd

from goldenswing.live import auction_value as av
from goldenswing.live.developing_value import DevelopingSeries
from goldenswing.playbooks import auction_value as pav
from goldenswing.playbooks.auction_value import (
    AuctionLVNTraversalPlaybook,
    AuctionValueAcceptancePlaybook,
)

NAN, INF = float("nan"), float("inf")


def _form():
    idx = pd.date_range("2026-01-05", periods=10, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [100.] * 10, "high": [101.] * 10,
         "low": [99.] * 10, "close": [100.] * 10,
         "volume": [10.] * 10}, index=idx)


def _trig(closes):
    idx = pd.date_range("2026-01-05", periods=len(closes),
                        freq="15min", tz="UTC")
    return pd.DataFrame(
        {"open": closes,
         "high": [c + 1 if not math.isnan(c) else c
                  for c in closes],
         "low": [c - 1 if not math.isnan(c) else c
                 for c in closes],
         "close": closes, "volume": [10.] * len(closes)},
        index=idx)


def test_unsorted_clock_is_absent_not_lookahead():
    idx = pd.to_datetime(
        ["2026-01-05 10:00", "2026-01-05 09:00",
         "2026-01-05 11:00", "2026-01-05 12:00",
         "2026-01-05 13:00", "2026-01-05 14:00"], utc=True)
    f = pd.DataFrame(
        {"open": [100.] * 6,
         "high": [101, 101, 200, 101, 101, 101],
         "low": [99.] * 6, "close": [100.] * 6,
         "volume": [10.] * 6}, index=idx)
    ds = DevelopingSeries(f)
    assert ds.day_positions(1) == []
    assert ds.at(5)["status"] != "ok"


def test_sequence_index_type_guard():
    prep = av.PreparedAuction(_form())
    for j in (1.5, True, "1", None, NAN):
        assert av.auction_sequence_at(prep, j) is None


def test_import_state_sanitized():
    pb = AuctionValueAcceptancePlaybook()
    for raw in (INF, "x", True, None, -5):
        pb.import_state({"processed": raw})
        assert pb._processed == -1
    pb.import_state({"processed": 7})
    assert pb._processed == 7
    pb.import_state(None)
    assert pb._processed == -1


def test_next_zone_total():
    pb = AuctionValueAcceptancePlaybook()
    pb.set_situation({"location": {"zones_above": [
        {"bottom": INF}, {"bottom": "x"}, "junk",
        {"bottom": NAN}, {"bottom": 105.0}]}})
    assert pb._next_zone(100.0, 1) == 105.0
    for snap in ({"location": "junk"},
                 {"location": {"zones_above": "junk"}}, None):
        pb.set_situation(snap)
        assert pb._next_zone(100.0, 1) is None
    assert pb._next_zone(100.0, 0) is None
    assert pb._next_zone(NAN, 1) is None


def test_value_anchor_finite_ordered():
    pb = AuctionValueAcceptancePlaybook()
    assert pb._value_anchor(
        {"status": "ok", "vah": NAN, "val": 1}) is None
    assert pb._value_anchor(
        {"status": "ok", "vah": 1, "val": 2}) is None
    assert pb._value_anchor(
        {"status": "ok", "vah": 2, "val": 1})["top"] == 2.0


def test_momentum_guards():
    pb = AuctionValueAcceptancePlaybook()
    assert pb._momentum_at("x", 1)["probe_direction"] == 0
    assert pb._momentum_at(1, NAN)["probe_direction"] == 0


def test_candidates_and_live_guards():
    pb = AuctionValueAcceptancePlaybook()
    assert pb.candidates(None) == []
    assert pb.live_signal([], True, _trig([100., 100.])) == []
    assert pb.live_signal([], INF, _trig([100., 100.])) == []


_SEQ_ACC = {
    "phase": "accepted", "direction": 1, "resolution_bar": 2,
    "resolution_ts": "x", "accept_edge": 100.0,
    "accept_poc": 99.0, "probe_ts": "x",
    "extreme_price": 102.0,
    "ref": {"poc": 99, "vah": 100, "val": 98,
            "day_key": "2026-01-05", "bars": 3},
    "outside_closes": 2, "identity": "i"}


def test_acceptance_corrupt_window_voids(monkeypatch):
    monkeypatch.setattr(pav._av, "auction_sequence_at",
                        lambda prep, j: dict(_SEQ_ACC))
    pb = AuctionValueAcceptancePlaybook()
    form = _form()
    pb.set_formation(form, "H1")
    prep = av.PreparedAuction(form)
    clean = _trig([100.5] * 12 + [100.2])
    assert pb._detect_at(prep, clean, 12, 5) is not None
    corrupt = _trig([100.5] * 12 + [NAN, 100.2])
    assert pb._detect_at(prep, corrupt, 13, 5) is None


def test_lvn_degenerate_levels(monkeypatch):
    state = {"status": "ok", "poc": 100, "vah": 102,
             "val": 98, "day_key": "2026-01-05", "bars": 5,
             "volume_basis": "tick_volume", "migration": None,
             "hvns": [INF, 103.0, "x", NAN],
             "lvns": [{"price": 100.5, "low": 100.0,
                       "high": 101.0, "below_hvn": 99.0,
                       "above_hvn": 102.0,
                       "below_hvn_share": 0.8,
                       "above_hvn_share": 0.9},
                      {"low": NAN, "high": 1}]}
    monkeypatch.setattr(
        pav._av, "lvn_crossing_at",
        lambda prep, j, p, c: {"direction": 1,
                               "lvn": state["lvns"][0],
                               "value": state})
    pb = AuctionLVNTraversalPlaybook()
    form = _form()
    pb.set_formation(form, "H1")
    prep = av.PreparedAuction(form)
    sig = pb._detect_at(prep, _trig([99.5, 100.5]), 1, 5)
    assert sig is not None
    assert sig.targets == [102.0, 103.0]
    state["lvns"][0]["below_hvn"] = NAN
    assert pb._detect_at(prep, _trig([99.5, 100.5]), 1, 5) is None
