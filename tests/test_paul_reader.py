"""Paul-style multi-TF reader tests (gapfix Paul reader).

Slices: 1 M30 in the stack, 2 per-TF chart read, 3 inter-TF
communication (agreement / confluence / descent / re-read),
4 confluence zones, 5 hold / move-stop / re-enter management,
6 alert discipline (runner level — see test_mt5_runner.py
additions), plus the JS/TS chart page (slice 3.11, chart
tests at the end).  The validity state is the conviction
aspect: one living object per setup, journaled, read by
hold / move-stop / re-enter — NOT a standalone engine.
"""
import numpy as np
import pandas as pd

from goldenswing.execution.judgment import (
    measure_decision_structure,
    verdict_from_structure,
)
from goldenswing.live.chart_read import (
    MIN_BARS,
    READER_TFS,
    ChartRead,
    read_chart,
)
from goldenswing.live.hierarchy import STACK_TFS
from goldenswing.live.multitf import (
    FIB_FRACTIONS,
    fib_levels_from_range,
    swing_range,
)
from goldenswing.live.reentry import (
    MAX_ATTEMPTS,
    ReentryBook,
    detect_stop_hunt,
    zone_intact,
)
from goldenswing.live.tf_reader import (
    CONFLUENCE_MIN_PIECES,
    DESCENT,
    MAX_REENTRY_ATTEMPTS,
    SetupValidity,
    TFReader,
)
from goldenswing.live.zones import fib_flip_zone_dict


# ------------------------------------------------------------ fixtures
def zigzag_frame(n=60, base=4200.0, trend=1.5, amp=8.0, period=11,
                 start="2026-09-14 00:00", freq="1h"):
    """A rising (trend>0) or falling (trend<0) zigzag: confirmed
    swings every ~period/2 bars, higher highs + higher lows
    when the trend runs up."""
    # Live stack frames are UTC-aware (feed tz_localize);
    # reader14c refuses naive-vs-aware clock guessing.
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    t = np.arange(n, dtype=float)
    mid = base + trend * t + amp * np.sin(2 * np.pi * t / period)
    close = mid.copy()
    # High/low track the close directly (+/- 1.5): a lagged
    # max(open, close) plateaus on the descending side and
    # find_swings (strictly greatest in +/-3) confirms nothing.
    open_ = close - 0.5
    high = close + 1.5
    low = close - 1.5
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close,
         "volume": np.full(n, 100.0)}, index=idx)


def flip_frame():
    """Price oscillated 4200..4300, broke up through the swing
    range's fib 0.5, and is pulling back to it from above —
    a measured long flip."""
    idx = pd.date_range("2026-09-14 00:00", periods=60, freq="1h")
    closes = np.empty(60)
    # Bars 0-29: triangle 4200..4300 (confirmed swings both
    # sides — the peaks/troughs are unique, not plateaus).
    tri = [4200.0, 4250.0, 4300.0, 4250.0]
    for i in range(30):
        closes[i] = tri[i % 4]
    # Bars 30-44: climb and break above 4250, hold above.
    closes[30:45] = np.linspace(4255.0, 4290.0, 15)
    # Bars 45-59: pull back toward the flip level, staying above.
    closes[45:] = np.linspace(4288.0, 4262.0, 15)
    open_ = closes - 0.5
    high = closes + 1.0
    low = closes - 1.0
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": closes,
         "volume": np.full(60, 100.0)}, index=idx)


def hunt_frame(stop=4250.0):
    """A long stop at 4250: bars wick below it and close back
    above — a hunt, not a break."""
    idx = pd.date_range("2026-09-14 00:00", periods=30, freq="1h")
    closes = np.full(30, 4260.0)
    lows = np.full(30, 4255.0)
    highs = np.full(30, 4265.0)
    # Both wicks sit inside the 6-bar hunt lookback (bars 24-29):
    # bar 25 wicks to 4245, bar 27 wicks deeper to 4240 — the
    # deepest wick is the hunt's reach.
    lows[25] = 4245.0
    closes[25] = 4262.0
    lows[27] = 4240.0
    closes[27] = 4258.0
    open_ = np.roll(closes, 1)
    open_[0] = closes[0]
    return pd.DataFrame(
        {"open": open_, "high": highs, "low": lows, "close": closes,
         "volume": np.full(30, 100.0)}, index=idx)


def hand_read(tf, *, bias=0, tl_low=None, tl_high=None, fib=None,
              poc=None, disp="absent", disp_dir=0, acc="absent",
              acc_dir=0):
    """A hand-built ChartRead — unit-testing the reader logic,
    not the frame geometry."""
    return ChartRead(
        tf=tf, bias=bias, bias_detail="hand",
        trendline_low=tl_low, trendline_high=tl_high,
        fib_levels=fib or [], poc=poc,
        displacement=disp, displacement_direction=disp_dir,
        acceptance=acc, acceptance_direction=acc_dir)


# ------------------------------------------------------------ slice 1: M30
def test_m30_in_stack():
    assert "M30" in STACK_TFS
    assert "M30" in READER_TFS
    # The reader covers nine TFs (H2 / M3 / M1 joined the set
    # after this pin was written; the pin is updated to the
    # reader as it stands).
    assert READER_TFS == ("D1", "H4", "H2", "H1", "M30", "M15",
                          "M5", "M3", "M1")


# -------------------------------------------------- slice 2: chart read
def test_fib_levels_0_through_1_2():
    levels = fib_levels_from_range(4300.0, 4200.0)
    assert [f for f, _ in levels] == list(FIB_FRACTIONS)
    by_frac = dict(levels)
    assert by_frac[0.0] == 4300.0
    assert by_frac[0.5] == 4250.0
    assert by_frac[1.0] == 4200.0
    assert by_frac[1.2] == 4180.0
    assert fib_levels_from_range(4200.0, 4200.0) == []


def test_read_chart_rising_frame():
    frame = zigzag_frame()
    read = read_chart(frame, tf="H1")
    assert read is not None
    assert read.bias == 1
    assert read.phase == "trend"
    assert len(read.swings_high) >= 2 and len(read.swings_low) >= 2
    # Rising lows: the HL trendline runs up.
    assert read.trendline_low is not None
    assert read.trendline_low[1][1] > read.trendline_low[0][1]
    assert len(read.fib_levels) == 8
    assert read.ote_band is not None
    assert read.ote_band[0] > read.ote_band[1]
    assert read.poc is not None
    assert read.bars_count == 60
    d = read.to_dict()
    assert d["tf"] == "H1" and d["bias"] == 1
    assert len(d["fib_levels"]) == 8


def test_read_chart_falling_frame():
    frame = zigzag_frame(trend=-1.5)
    read = read_chart(frame, tf="H4")
    assert read is not None
    assert read.bias == -1
    assert read.phase == "trend"
    assert read.trendline_high is not None
    assert read.trendline_high[1][1] < read.trendline_high[0][1]


def test_read_chart_absent_when_too_short_or_missing():
    assert read_chart(zigzag_frame(n=MIN_BARS - 1), tf="H1") is None
    assert read_chart(None, tf="H1") is None
    # A flat frame has no swings: bias 0, fib empty — read, not invented.
    flat = zigzag_frame(trend=0.0, amp=0.0)
    read = read_chart(flat, tf="H1")
    assert read is not None
    assert read.bias == 0
    assert read.fib_levels == []


def test_read_chart_reaction_at_the_level():
    # A strong last bar through the level: the reaction answers
    # on THIS TF's bars, with the one reaction measure.
    frame = zigzag_frame()
    last = len(frame) - 1
    frame.iloc[last, frame.columns.get_loc("close")] = 4300.0
    frame.iloc[last, frame.columns.get_loc("open")] = 4240.0
    frame.iloc[last, frame.columns.get_loc("high")] = 4301.0
    frame.iloc[last, frame.columns.get_loc("low")] = 4239.0
    read = read_chart(frame, tf="M15", direction=1,
                      level=4250.0, stop=4230.0)
    assert read is not None
    assert read.displacement in ("weak", "strong")
    assert read.displacement_direction == 1
    # Without the candidate's geometry the reaction reads absent.
    read2 = read_chart(frame, tf="M15")
    assert read2.displacement == "absent"
    assert read2.acceptance == "absent"


def test_swing_range_and_fib_flip_zone():
    frame = flip_frame()
    rng = swing_range(frame)
    assert rng is not None
    hi, lo = rng
    assert hi > lo
    zone = fib_flip_zone_dict(frame, direction=1, tf="H1")
    assert zone is not None
    assert zone["kind"] == "fib_flip"
    assert zone["side"] == "support"
    assert zone["tf"] == "H1"
    assert zone["level"] == dict(
        fib_levels_from_range(hi, lo))[0.5]
    assert zone["bottom"] < zone["level"] < zone["top"]
    assert zone["status"] == "active"
    assert zone["ote_band"]  # the OTE rides the zone
    # A falling frame never flips to support: no zone.
    falling = zigzag_frame(trend=-1.5)
    assert fib_flip_zone_dict(falling, direction=1,
                              tf="H1") is None
    # A short flip needs the mirror break (down through 0.5).
    assert fib_flip_zone_dict(frame, direction=-1,
                              tf="H1") is None


# ------------------------------------------- slice 3: TF communication
def test_tf_reader_read_all_absent_tfs():
    reader = TFReader({"H1": zigzag_frame(), "M15": zigzag_frame()})
    reads = reader.read_all(direction=1, level=4250.0, stop=4230.0)
    assert set(reads) == set(READER_TFS)
    assert reads["H1"] is not None
    assert reads["M15"] is not None
    assert reads["D1"] is None  # absent, never invented
    assert reads["M30"] is None
    reader.refresh({"D1": zigzag_frame()})
    assert reader.read_all()["D1"] is not None


def test_tf_agreement_majority_tie_absent():
    reader = TFReader()
    reads = {
        "D1": hand_read("D1", bias=1),
        "H4": hand_read("H4", bias=1),
        "H1": hand_read("H1", bias=-1),
        "M30": hand_read("M30", bias=0),
        "M15": None,
        "M5": hand_read("M5", bias=1),
    }
    agr = reader.tf_agreement(reads, 1)
    assert agr["majority"] == 1
    assert agr["agree"] == ["D1", "H4", "M5"]
    assert agr["conflict"] == ["H1"]
    # Absent is the union: M30 was read and is flat (neutral);
    # H2 / M15 / M3 / M1 had no read at all (missing).  The
    # reader covers nine TFs, so the three TFs this hand-built
    # reads dict does not mention are missing too.
    assert agr["absent"] == ["H2", "M30", "M15", "M3", "M1"]
    assert agr["neutral"] == ["M30"]
    assert agr["missing"] == ["H2", "M15", "M3", "M1"]
    # A tie votes nothing.
    tied = dict(reads)
    tied["M5"] = hand_read("M5", bias=-1)
    assert reader.tf_agreement(tied, 1)["majority"] == 0
    # No measured bias at all votes nothing.
    assert reader.tf_agreement(
        {tf: None for tf in READER_TFS}, 1)["majority"] == 0


def test_confluence_votes_at_two_pieces():
    reader = TFReader({"H1": zigzag_frame()})
    zone = {"top": 4270.0, "bottom": 4250.0, "tf": "H1",
            "status": "active", "touches": 1}
    reads = {
        "D1": hand_read("D1", bias=1),
        "H4": hand_read("H4", bias=1,
                        tl_low=((10, 4240.0), (20, 4250.0))),
        "H1": hand_read("H1", bias=1,
                        fib=[(0.5, 4260.0), (0.618, 4245.0),
                             (0.786, 4230.0)],
                        poc=4261.0),
        "M30": None, "M15": None, "M5": None,
    }
    conf = reader.confluence_read(reads, direction=1, zone=zone)
    # trendline (rising lows) + fib_flip (zone mid 4260 at the
    # 0.5 level) + poc (4261 near the zone) + fresh_zone.
    assert conf["score"] >= 2
    assert conf["direction"] == 1
    assert "fresh_zone" in conf["pieces"]
    assert conf["zone"]["top"] == 4270.0
    # Fewer than two pieces: a note, not a vote.
    thin = reader.confluence_read(
        {"H1": hand_read("H1", bias=1)}, direction=1, zone=None)
    assert thin["score"] < CONFLUENCE_MIN_PIECES
    assert thin["direction"] == 0


def test_descent_routing_hunt_and_setup():
    reader = TFReader()
    reads = {
        "D1": hand_read("D1", bias=1),
        "H4": hand_read("H4", bias=1),
        "H1": hand_read("H1", bias=1),
        "M30": hand_read("M30", bias=1, disp="weak", disp_dir=1,
                         acc="accepted", acc_dir=1),
        "M15": hand_read("M15", bias=1, disp="strong", disp_dir=1,
                         acc="forming", acc_dir=1),
        "M5": hand_read("M5", bias=1),
    }
    conf = {"zone": {"top": 4270.0, "bottom": 4250.0, "tf": "H1"},
            "pieces": ["trendline:H4", "fib_flip:H1"], "score": 2,
            "direction": 1}
    # D1-born: M30 is the first descent target that confirms.
    hunt_tf, decision, reason = reader.descent_route(
        "D1", reads, direction=1, confluence=conf)
    assert (hunt_tf, decision) == ("M30", "hunt")
    assert "M30" in reason
    # H4-born descends to H1 / M30 / M15.
    assert DESCENT["H4"] == ("H1", "M30", "M15")
    assert DESCENT["H1"] == ("M15", "M5")
    # No lower TF confirms: WAIT for confirmation — never the
    # setup's own entry (owner case 2026-12-11, shipped in
    # 94231c1: the old setup fallback entered the Dec 2-3 OB
    # long unconfirmed and was swept).
    cold = {tf: hand_read(tf, bias=1) for tf in READER_TFS}
    hunt_tf, decision, _ = reader.descent_route(
        "D1", cold, direction=1, confluence=conf)
    assert (hunt_tf, decision) == ("D1", "wait")
    # The two setup fallbacks that remain: no lower TF readable
    # at all (absent frames — degraded data, never a block),
    # and first-touch execution declared AND validated.
    hunt_tf, decision, _ = reader.descent_route(
        "D1", {}, direction=1, confluence=conf)
    assert (hunt_tf, decision) == ("D1", "setup")
    hunt_tf, decision, _ = reader.descent_route(
        "D1", cold, direction=1, confluence=conf,
        first_touch_declared=True, first_touch_validated=True)
    assert (hunt_tf, decision) == ("D1", "setup")
    # A conflicting lower TF is skipped, not hunted.
    mixed = dict(reads)
    mixed["M30"] = hand_read("M30", bias=-1, disp="strong",
                             disp_dir=-1, acc="accepted", acc_dir=-1)
    hunt_tf, decision, _ = reader.descent_route(
        "D1", mixed, direction=1, confluence=conf)
    assert (hunt_tf, decision) == ("M15", "hunt")


def test_entry_source_decision_journaled():
    reader = TFReader()
    reads = {tf: hand_read(tf, bias=1) for tf in READER_TFS}
    reads["M15"] = hand_read("M15", bias=1, disp="weak", disp_dir=1,
                             acc="accepted", acc_dir=1)
    conf = {"zone": {"top": 4270.0, "bottom": 4250.0, "tf": "H1"},
            "pieces": ["trendline:H4", "fib_flip:H1"], "score": 2,
            "direction": 1}
    dec = reader.entry_source_decision(
        {"setup_id": "MT5-test-1", "playbook": "order_block",
         "birth_tf": "H1", "direction": 1}, reads, conf)
    assert dec["decision"] == "hunt"
    assert dec["hunt_tf"] == "M15"
    assert dec["birth_tf"] == "H1"
    assert dec["setup_id"] == "MT5-test-1"
    assert "M15" in dec["reason"]


def test_reread_at_fire_refreshes():
    reader = TFReader({"H1": zigzag_frame()})
    first = reader.reread_at_fire(direction=1)
    assert first["H1"] is not None and first["D1"] is None
    # New frames in: the re-read sees them (no stale stamp).
    second = reader.reread_at_fire(
        {"D1": zigzag_frame(trend=-1.5), "H1": zigzag_frame()},
        direction=1)
    assert second["D1"] is not None
    assert second["D1"].bias == -1


# --------------------------------------------- slice 5: validity state
def test_validity_state_holds_and_journals():
    reader = TFReader({"H1": zigzag_frame()})
    reads = {tf: hand_read(tf, bias=1) for tf in READER_TFS}
    reads["H4"] = hand_read("H4", bias=1,
                            tl_low=((10, 4240.0), (20, 4250.0)))
    zone = {"top": 4270.0, "bottom": 4250.0, "tf": "H1",
            "status": "active", "touches": 1}
    validity = reader.validity_for(
        {"setup_id": "MT5-test-1", "playbook": "order_block"},
        reads, direction=1, entry=4260.0, stop=4245.0,
        invalidation=4245.0, zone=zone)
    assert validity.holds is True
    assert validity.zone_intact is True
    assert validity.thesis_intact is True
    assert validity.stop_belongs_at is not None
    # The stop trails under the structure: above the old stop.
    assert validity.stop_belongs_at >= 4250.0
    assert validity.reentry_left == MAX_REENTRY_ATTEMPTS
    d = validity.to_dict()
    assert d["holds"] is True
    assert d["zone"]["tf"] == "H1"
    assert d["reentry_attempts"] == 0


def test_validity_zone_dead_on_close_through():
    # Last close below the zone bottom: the zone is dead.
    frame = zigzag_frame()
    frame.iloc[-1, frame.columns.get_loc("close")] = 4200.0
    reader = TFReader({"H1": frame})
    reads = {tf: hand_read(tf, bias=1) for tf in READER_TFS}
    zone = {"top": 4270.0, "bottom": 4250.0, "tf": "H1",
            "status": "active", "touches": 1}
    validity = reader.validity_for(
        {"setup_id": "MT5-test-2", "playbook": "order_block"},
        reads, direction=1, entry=4260.0, stop=4245.0,
        invalidation=4245.0, zone=zone)
    assert validity.zone_intact is False
    assert validity.holds is False
    assert "zone broken" in validity.reason


def test_validity_thesis_breaks_on_htf_flip():
    reader = TFReader({"H1": zigzag_frame()})
    reads = {tf: hand_read(tf, bias=1) for tf in READER_TFS}
    reads["D1"] = hand_read("D1", bias=-1)  # D1 flipped against
    zone = {"top": 4270.0, "bottom": 4250.0, "tf": "H1",
            "status": "active", "touches": 1}
    validity = reader.validity_for(
        {"setup_id": "MT5-test-3", "playbook": "order_block"},
        reads, direction=1, entry=4260.0, stop=4245.0,
        invalidation=4245.0, zone=zone)
    assert validity.thesis_intact is False
    assert validity.holds is False


def test_validity_entry_moved_on_hunt():
    reader = TFReader()
    reads = {tf: hand_read(tf, bias=1) for tf in READER_TFS}
    reads["M15"] = hand_read("M15", bias=1, disp="weak", disp_dir=1,
                             acc="accepted", acc_dir=1)
    zone = {"top": 4270.0, "bottom": 4250.0, "tf": "H1",
            "status": "active", "touches": 1}
    validity = reader.validity_for(
        {"setup_id": "MT5-test-4", "playbook": "order_block",
         "birth_tf": "H1"},
        reads, direction=1, entry=4260.0, stop=4245.0,
        invalidation=4245.0, zone=zone)
    # H1-born, M15 confirms: the entry moves to the zone's
    # proximal edge (top, for a long pullback into support).
    assert validity.entry_moved_to == 4270.0


def test_setup_validity_is_state_not_engine():
    v = SetupValidity(setup_id="x", playbook="order_block",
                      direction=1, reentry_attempts=2)
    assert v.holds is True  # zone + thesis intact by default
    assert v.reentry_left == 0
    assert v.to_dict()["reentry_left"] == 0


# --------------------------------------------- slice 5: re-entry
def test_detect_stop_hunt_wick_not_break():
    frame = hunt_frame()
    got = detect_stop_hunt(frame, direction=1, stop=4250.0)
    assert got["hunted"] is True
    assert got["wick"] == 4240.0
    assert "close back inside" in got["reason"]
    # A close THROUGH the stop is a real break, not a hunt.
    broken = hunt_frame()
    broken.iloc[27, broken.columns.get_loc("close")] = 4245.0
    got2 = detect_stop_hunt(broken, direction=1, stop=4250.0)
    assert got2["hunted"] is False
    assert "dead" in got2["reason"]
    # No wick beyond the stop: no hunt.
    calm = hunt_frame()
    calm["low"] = 4255.0
    assert detect_stop_hunt(calm, direction=1,
                            stop=4250.0)["hunted"] is False
    # No frame: never a hunt (absent, never invented).
    assert detect_stop_hunt(None, direction=1,
                            stop=4250.0)["hunted"] is False


def test_zone_intact_wick_vs_close():
    frame = hunt_frame()
    assert zone_intact(frame, direction=1, zone_top=4270.0,
                       zone_bottom=4250.0) is True  # wicks only
    broken = hunt_frame()
    broken.iloc[-1, broken.columns.get_loc("close")] = 4240.0
    assert zone_intact(broken, direction=1, zone_top=4270.0,
                       zone_bottom=4250.0) is False
    assert zone_intact(None, direction=1, zone_top=4270.0,
                       zone_bottom=4250.0) is False


def test_reentry_book_caps_arrival_and_death():
    book = ReentryBook(expiry_bars=24)
    slot = book.arm(playbook="order_block", direction=1,
                    zone_top=4270.0, zone_bottom=4250.0, zone_tf="H1",
                    invalidation=4245.0, entry_level=4260.0,
                    bar0=100, parent_alert_id="MT5-test-1",
                    hunt_wick=4240.0)
    assert slot is not None
    assert slot.attempts == 0
    # Same idea again: refresh, don't stack.
    assert book.arm(playbook="order_block", direction=1,
                    zone_top=4270.0, zone_bottom=4250.0, zone_tf="H1",
                    invalidation=4245.0, entry_level=4260.0,
                    bar0=101, parent_alert_id="MT5-test-1") is slot
    assert len(book.slots) == 1
    # The attempt cap is a wall: no third hunt.
    assert book.arm(playbook="order_block", direction=-1,
                    zone_top=4270.0, zone_bottom=4250.0, zone_tf="H1",
                    invalidation=4275.0, entry_level=4260.0,
                    bar0=100, parent_alert_id="MT5-test-2",
                    attempts=MAX_ATTEMPTS) is None
    # Price back inside the zone: arrival (the caller re-arms).
    frame = zigzag_frame()
    arrived = book.maintain(mid=4260.0, frame_h1=frame,
                            current_h1_bar=105)
    assert arrived == [slot]
    assert book.slots == []
    # A close through the far edge kills the slot.
    book.arm(playbook="order_block", direction=1,
             zone_top=4270.0, zone_bottom=4250.0, zone_tf="H1",
             invalidation=4245.0, entry_level=4260.0, bar0=100,
             parent_alert_id="MT5-test-3")
    dead_frame = zigzag_frame()
    dead_frame.iloc[-1, dead_frame.columns.get_loc("close")] = 4200.0
    assert book.maintain(mid=4300.0, frame_h1=dead_frame,
                         current_h1_bar=105) == []
    assert book.slots == []
    # Owner 2026-12-12: no bar budget lapses the slot — 25
    # bars on with the zone intact it still waits.
    book.arm(playbook="order_block", direction=1,
             zone_top=4270.0, zone_bottom=4250.0, zone_tf="H1",
             invalidation=4245.0, entry_level=4260.0, bar0=100,
             parent_alert_id="MT5-test-4")
    assert book.maintain(mid=4300.0, frame_h1=zigzag_frame(),
                         current_h1_bar=100 + 25) == []
    assert len(book.slots) == 1
    # A fill clears every slot.
    book.arm(playbook="order_block", direction=1,
             zone_top=4270.0, zone_bottom=4250.0, zone_tf="H1",
             invalidation=4245.0, entry_level=4260.0, bar0=100,
             parent_alert_id="MT5-test-5")
    book.clear()
    assert book.slots == []


# --------------------------------- judgment: the reader's reads join
def _candidate(direction=1, entry=4260.0, stop=4245.0):
    return {"direction": direction, "entry": entry, "stop": stop,
            "intended_tf": "H1", "targets": [4300.0]}


def test_judgment_reader_aggregates_join_as_measured_reads():
    reader = TFReader()
    reads = {tf: hand_read(tf, bias=1) for tf in READER_TFS}
    agr = reader.tf_agreement(reads, 1)
    conf = {"zone": {"top": 4270.0, "bottom": 4250.0, "tf": "H1"},
            "pieces": ["trendline:H4", "fib_flip:H1"], "score": 2,
            "direction": 1,
            "note": "confluence at 4260.0 (H1): trendline, fib_flip"}
    frame = zigzag_frame()
    last = len(frame) - 1
    frame.iloc[last, frame.columns.get_loc("close")] = 4300.0
    frame.iloc[last, frame.columns.get_loc("open")] = 4240.0
    frame.iloc[last, frame.columns.get_loc("high")] = 4301.0
    frame.iloc[last, frame.columns.get_loc("low")] = 4239.0
    structure = measure_decision_structure(
        candidate=_candidate(), evidence={}, context={},
        frames={"H1": frame}, entry_tf="H1",
        reader={"chart_reads": reads, "tf_agreement": agr,
                "confluence": conf})
    names = [r[0] for r in structure.reads]
    assert "tf_agreement" in names
    assert "confluence" in names
    assert structure.chart_reads["H1"]["bias"] == 1
    assert structure.tf_agreement["majority"] == 1
    assert structure.confluence["direction"] == 1
    # The take rule is unchanged in form: >=2 measured reads +
    # the reaction answering.  The reader's aggregates supply
    # the reads; the reaction supplies the answer.
    verdict = verdict_from_structure(structure, _candidate())
    assert verdict["decision"] == "take"
    # Without the reader the same candidate still needs its
    # own measured reads — the reader adds, never replaces.
    bare = measure_decision_structure(
        candidate=_candidate(), evidence={}, context={},
        frames={"H1": frame}, entry_tf="H1")
    assert "tf_agreement" not in [r[0] for r in bare.reads]


def test_judgment_reader_no_vote_when_no_majority_or_confluence():
    reads = {tf: hand_read(tf, bias=0) for tf in READER_TFS}
    reader = TFReader()
    agr = reader.tf_agreement(reads, 1)
    conf = {"zone": None, "pieces": [], "score": 0, "direction": 0,
            "note": "no pieces met"}
    structure = measure_decision_structure(
        candidate=_candidate(), evidence={}, context={}, frames=None,
        reader={"chart_reads": reads, "tf_agreement": agr,
                "confluence": conf})
    names = [r[0] for r in structure.reads]
    assert "tf_agreement" not in names
    assert "confluence" not in names
    # Absent reads cast nothing — the verdict abstains.
    verdict = verdict_from_structure(structure, _candidate())
    assert verdict["decision"] == "abstain"


# ------------------------------------------------- runner level (slices 5/6)
from types import SimpleNamespace as _NS

from goldenswing.execution.executor import OrderRequest, OrderResult
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.live.hierarchy import TimeframeStack


class _RunnerFakeExecutor:
    def __init__(self):
        self.orders: list[dict] = []
        self.modifies: list[tuple] = []
        self.closes: list[tuple] = []
        self._ticket = 9000
        self._positions: list = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def place_order(self, request):
        from goldenswing.execution.executor import Position
        self._ticket += 1
        self.orders.append({"ticket": self._ticket,
                            "symbol": request.symbol,
                            "direction": request.direction,
                            "volume": request.volume,
                            "sl": request.stop_loss,
                            "tp": request.take_profit})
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
        self.modifies.append((ticket, sl))
        for p in self._positions:
            if p.ticket == ticket:
                p.sl = sl
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        self.closes.append((ticket, volume))
        self._positions = [p for p in self._positions
                           if p.ticket != ticket]
        return OrderResult(True, ticket=ticket)


def _test_runner(tmp_path, **cfg_kw):
    # The order path reads the feed (account state / margin), so
    # the runner gets a fake MT5 feed like test_mt5_runner's —
    # the stack is replaced with the test frames afterwards.
    from mt5_fakes import FakeMT5

    from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False,
        **cfg_kw)
    return MT5Runner(cfg, feed=feed, executor=_RunnerFakeExecutor())


def _stack_all_frames():
    """All six reader TFs on rising zigzag bars."""
    return TimeframeStack.from_frames(
        {tf: zigzag_frame() for tf in READER_TFS})


class _StubPlaybook:
    def __init__(self, name, sig):
        self.name = name
        self._sig = sig

    def live_signal(self, states, t, df=None):
        return [self._sig]

    def check_live_signal(self, signal, ctx):
        return True, ""


class _StubEngine:
    def hard_line_findings(self, pb, sig, ctx, spread_px=None):
        return [{"check": "hard_line", "ok": True, "reason": "",
                 "group": "hard_lines"}]

    def hard_line_check(self, pb, sig, ctx, spread_px=None):
        return True, ""

    def score_live_signal(self, pb, sig, ctx,
                          hierarchy_verdict=None):
        return 85.0, ["stub-bonus"]


def _drive_one(runner, pb, h1, *, verdict, zone_d=None):
    from goldenswing.playbooks.base import EngineContext
    ctx = EngineContext(df=h1, states=[], years=0.0,
                        instrument="XAUUSD")
    stats = {"signals": 0, "gated": 0}
    runner._run_one_playbook(
        pb, sig_ctx=(ctx, _StubEngine()), frame=h1,
        t=len(h1) - 1, verdict=verdict, stats=stats,
        zone_d=zone_d, funding=None)
    return stats


def _take_frame():
    """Rising zigzag with a strong last bar through 4260 — the
    reaction answers at the level."""
    frame = zigzag_frame()
    last = len(frame) - 1
    frame.iloc[last, frame.columns.get_loc("close")] = 4300.0
    frame.iloc[last, frame.columns.get_loc("open")] = 4240.0
    frame.iloc[last, frame.columns.get_loc("high")] = 4301.0
    frame.iloc[last, frame.columns.get_loc("low")] = 4239.0
    return frame


_ZONE_D = {"top": 4270.0, "bottom": 4250.0, "tf": "H1",
           "status": "active", "touches": 1}


def _verdict(direction=1):
    return {"bias_d1": 1, "bias_h4": 1, "regime": "trend",
            "direction": direction, "trigger": "tick-cross",
            "entry_clock": "H1", "amd_phase": "accumulation",
            "qm": {"status": "none"}, "volume": {}}


def test_runner_reader_measure_and_control(tmp_path):
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    data = runner._reader_measure(
        playbook="order_block", direction=1, entry=4260.0,
        stop=4245.0, zone_d=_ZONE_D,
        alert_id="MT5-order_block-1", birth_tf="H1")
    assert data is not None
    assert set(data["chart_reads"]) == set(READER_TFS)
    assert data["tf_agreement"]["majority"] == 1
    assert data["confluence"]["direction"] == 1
    assert data["validity"]["holds"] is True
    assert data["entry_source"]["decision"] in ("hunt", "setup")
    assert "MT5-order_block-1" in runner._reader_validity
    # The control: reader off -> no measurement, decisions keep
    # their pre-reader shape.
    off = _test_runner(tmp_path, reader_enabled=False)
    off._stack = _stack_all_frames()
    assert off._reader_measure(
        playbook="order_block", direction=1, entry=4260.0,
        stop=4245.0, zone_d=_ZONE_D,
        alert_id="MT5-order_block-1", birth_tf="H1") is None


def test_runner_alert_discipline(tmp_path):
    # TAKE: the reaction answers at the level -> exactly one
    # signal alert, and its text names the take.
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    h1 = _take_frame()
    runner._stack.frames["H1"] = h1
    sent: list[str] = []
    runner._send_alert = lambda text, *a, **k: sent.append(str(text))
    sig = _NS(direction=1, score=80.0, entry_ref=4260.0,
              invalidation=4245.0, targets=[4300.0], atr=10.0,
              index=len(h1) - 1, factors=["stub"])
    _drive_one(runner, _StubPlaybook("order_block", sig), h1,
               verdict=_verdict(1), zone_d=dict(_ZONE_D))
    signal_alerts = [t for t in sent if t.startswith(("✅ TAKE","⛔ NOT TAKEN"))]
    assert len(signal_alerts) == 1
    assert "NOT TAKEN —" in signal_alerts[0]  # stub order refused: TAKE means taken (2026-12-14)
    assert "reader:" in signal_alerts[0]
    # The journal carries the take the alert rode on.
    takes = [r for r in runner.journal.records()
             if (r.get("judgment") or {}).get("decision") == "take"]
    assert takes, "no take judgment in the journal"

    # ABSTAIN: a short fighting a rising market -> the judgment
    # abstains -> NO signal alert at all.
    runner2 = _test_runner(tmp_path)
    runner2._stack = _stack_all_frames()
    h1b = zigzag_frame()
    sent2: list[str] = []
    runner2._send_alert = lambda text, *a, **k: sent2.append(str(text))
    sig2 = _NS(direction=-1, score=80.0, entry_ref=4260.0,
               invalidation=4275.0, targets=[4220.0], atr=10.0,
               index=len(h1b) - 1, factors=["stub"])
    _drive_one(runner2, _StubPlaybook("order_block", sig2), h1b,
               verdict=_verdict(-1), zone_d=dict(_ZONE_D))
    assert [t for t in sent2 if t.startswith(("✅ TAKE","⛔ NOT TAKEN"))] == []
    # The refusal IS in the journal.  Since the wait semantics
    # shipped (owner case 2026-12-11, 94231c1) this short —
    # 9 TFs conflicting, no lower TF confirming — is refused
    # BEFORE judgment as path.wait_for_confirmation; it never
    # reaches the judgment seam, so judgment.abstain is no
    # longer the code this case journals.  The discipline pin
    # is unchanged: no TAKE alert, refusal journaled by name.
    def _has_code(records, code):
        for r in records:
            if r.get("reason_code") == code:
                return True
            dec = r.get("decision")
            if isinstance(dec, dict) and dec.get(
                    "reason_code") == code:
                return True
        return False
    assert _has_code(runner2.journal.records(),
                     "path.wait_for_confirmation"), \
        "no path.wait_for_confirmation in the journal — the " \
        "unconfirmed case was not refused by name"


def test_runner_reader_chart_page_builds(tmp_path):
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    h1 = _take_frame()
    runner._stack.frames["H1"] = h1
    data = runner._reader_measure(
        playbook="order_block", direction=1, entry=4260.0,
        stop=4245.0, zone_d=_ZONE_D,
        alert_id="MT5-order_block-1", birth_tf="H1")
    sig = _NS(direction=1, entry_ref=4260.0, invalidation=4245.0,
              targets=[4300.0], atr=10.0)
    page = runner._build_reader_chart_page(
        sig, _verdict(1), alert_id="MT5-order_block-1",
        playbook="order_block", reader_data=data)
    assert page is not None
    assert page.name == "MT5-order_block-1-reader.html"
    assert page.exists()
    text = page.read_text(encoding="utf-8")
    assert "LightweightCharts" in text
    # The fib titles ("fib 0.5", ...) are drawn by the JS at
    # runtime; the page carries the fib LEVELS in the embedded
    # model JSON (frac 0.5 present) + the renderer that draws them.
    assert '"frac":0.5' in text
    assert '"frac":1.2' in text
    assert "buildReaderChart" in text
    assert "trendlines" in text


class _FakeDocSender:
    """A sender that only records document sends."""

    def __init__(self, *, fail=False):
        self.docs: list = []
        self.fail = fail

    def send_document(self, path, caption=None):
        self.docs.append((path, caption))
        if self.fail:
            raise RuntimeError("document send boom")
        return _NS(delivered=True)


class _LegacyDocSender:
    """send_document without caption support (TypeError)."""

    def __init__(self):
        self.docs: list = []

    def send_document(self, path):
        # Real legacy shape: no caption parameter at all — the
        # signature-filtered sender call drops caption/mirror.
        self.docs.append(path)
        return _NS(delivered=True)


def _drive_take(runner, h1):
    sig = _NS(direction=1, score=80.0, entry_ref=4260.0,
              invalidation=4245.0, targets=[4300.0], atr=10.0,
              index=len(h1) - 1, factors=["stub"])
    _drive_one(runner, _StubPlaybook("order_block", sig), h1,
               verdict=_verdict(1), zone_d=dict(_ZONE_D))


def test_runner_reader_chart_page_sent_on_take(tmp_path):
    # Slice 6 (chart delivery): on a take, the reader page goes
    # out as a document — not just a filename in the alert text.
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    h1 = _take_frame()
    runner._stack.frames["H1"] = h1
    sent: list[str] = []
    runner._send_alert = lambda text, *a, **k: sent.append(str(text))
    sender = _FakeDocSender()
    runner.senders = [sender]
    _drive_take(runner, h1)
    signal_alerts = [t for t in sent if t.startswith(("✅ TAKE","⛔ NOT TAKEN"))]
    assert len(signal_alerts) == 1
    assert "chart:" in signal_alerts[0]
    assert len(sender.docs) == 1
    path, caption = sender.docs[0]
    assert str(path).endswith("-reader.html")
    assert path.exists()
    assert "Paul-shaped" in (caption or "")


def test_runner_reader_chart_page_not_sent_without_page(tmp_path):
    # Reader off -> no reader page exists -> no document call.
    runner = _test_runner(tmp_path, reader_enabled=False)
    runner._stack = _stack_all_frames()
    h1 = _take_frame()
    runner._stack.frames["H1"] = h1
    sent: list[str] = []
    runner._send_alert = lambda text, *a, **k: sent.append(str(text))
    sender = _FakeDocSender()
    runner.senders = [sender]
    _drive_take(runner, h1)
    assert len([t for t in sent if t.startswith(("✅ TAKE","⛔ NOT TAKEN"))]) == 1
    assert sender.docs == []


def test_runner_reader_chart_failure_does_not_break_alert(tmp_path):
    # A document failure is journaled and never raised: the
    # alert still goes out and the order still places.
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    h1 = _take_frame()
    runner._stack.frames["H1"] = h1
    sent: list[str] = []
    runner._send_alert = lambda text, *a, **k: sent.append(str(text))
    sender = _FakeDocSender(fail=True)
    runner.senders = [sender]
    _drive_take(runner, h1)
    assert len([t for t in sent if t.startswith(("✅ TAKE","⛔ NOT TAKEN"))]) == 1
    # The drive reached the order path anyway — the terminal
    # record carries an order outcome (in this harness the
    # friction gate refuses on unmeasurable spread; the point
    # is the path ran, not that it filled).  The analytical
    # take survived the refusal on the same record.
    terminal = [r for r in runner.journal.records()
                if r.get("type") == "evaluation"
                and (r.get("decision") or {}).get("order_result")]
    assert terminal, "no terminal order record — the drive died " \
        "before the order path"
    assert terminal[-1]["decision"]["order_result"] in (
        "filled", "placed_pending", "rejected",
        "refused_in_order_path", "layer_no_order")
    assert terminal[-1]["decision"].get("analytical_result") \
        == "accepted"
    notes = [r for r in runner.journal.records()
             if r.get("type") == "note"
             and "reader chart send failed" in (r.get("text") or "")]
    assert notes, "document failure never journaled"


def test_runner_reader_chart_page_sent_to_legacy_sender(tmp_path):
    # The TypeError fallback: a sender without caption support
    # still gets the page, without a caption.
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    h1 = _take_frame()
    runner._stack.frames["H1"] = h1
    sent: list[str] = []
    runner._send_alert = lambda text, *a, **k: sent.append(str(text))
    sender = _LegacyDocSender()
    runner.senders = [sender]
    _drive_take(runner, h1)
    assert len([t for t in sent if t.startswith(("✅ TAKE","⛔ NOT TAKEN"))]) == 1
    assert len(sender.docs) == 1
    assert str(sender.docs[0]).endswith("-reader.html")


def test_runner_reader_validity_for_hold_input(tmp_path):
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=4245.0, entry_ref=4260.0,
                       targets=[4300.0], atr=10.0,
                       alert_id="MT5-order_block-1", bar_index=5)
    runner.tick_manager.open(ticket=101, request=req,
                             fill_price=4260.0, entry_bar=6)
    pos = runner.tick_manager.position(101)
    ctx = {"playbook": "order_block", "zone_d": dict(_ZONE_D),
           "invalidation": 4245.0,
           "profile": _NS(validity_window_bars=24)}
    validity = runner._reader_validity_for(101, pos, ctx, elapsed=5)
    assert validity is not None
    assert validity.holds is True
    # The last close through the zone's far edge: no hold.
    h1 = zigzag_frame()
    h1.iloc[-1, h1.columns.get_loc("close")] = 4200.0
    runner._stack.frames["H1"] = h1
    assert runner._reader_validity_for(
        101, pos, ctx, elapsed=5).holds is False
    # Owner 2026-12-12: past the declared horizon the hold is
    # re-judged on evidence, never ended by elapsed bars.
    runner._stack.frames["H1"] = zigzag_frame()
    past = runner._reader_validity_for(101, pos, ctx, elapsed=25)
    assert past is not None and past.holds is True


def test_runner_reentry_hookup_and_rearm(tmp_path):
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    # Hunt bars on H1: wicks below the stop, closes back inside.
    h1 = zigzag_frame()
    h1.iloc[-1, h1.columns.get_loc("low")] = 4235.0
    h1.iloc[-1, h1.columns.get_loc("close")] = 4258.0
    h1.iloc[-2, h1.columns.get_loc("low")] = 4240.0
    h1.iloc[-2, h1.columns.get_loc("close")] = 4262.0
    runner._stack.frames["H1"] = h1
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=4245.0, entry_ref=4260.0,
                       targets=[4300.0], atr=10.0,
                       alert_id="MT5-order_block-1", bar_index=5)
    runner.tick_manager.open(ticket=101, request=req,
                             fill_price=4260.0, entry_bar=6)
    runner._position_ctx[101] = {
        "playbook": "order_block", "zone_d": dict(_ZONE_D),
        "invalidation": 4245.0, "clock_tf": "H1",
        "entry_total": 70.0}
    stats: dict = {"reconciled_closed": 0}
    runner._record_close(101, 4246.0, "stop", stats)
    # The hunt parked the idea (a loss at the stop, wick below
    # it, close back inside, zone intact).
    book = runner._reentry_book
    assert book is not None and len(book.slots) == 1
    slot = book.slots[0]
    assert slot.parent_alert_id == "MT5-order_block-1"
    assert slot.direction == 1
    assert slot.hunt_wick == 4235.0
    # Price back inside the zone: arrival re-arms the idea as a
    # tracked setup through the normal seam (new candidate, its
    # own verdict — never a bypass).
    runner._maintain_reentry_book(mid=4260.0)
    assert book.slots == []
    assert runner._reentry_attempts["MT5-order_block-1"] == 1
    rearmed = runner._setup_store.get(
        "MT5-order_block-1-reentry-1")
    assert rearmed is not None
    assert rearmed.armed
    assert rearmed.direction == 1
    assert rearmed.kind == "reentry"
    assert rearmed.entry_zone == [4250.0, 4270.0]


def test_risk_gates_untouched_with_reader_on(tmp_path):
    """§3.9: the reader never touches the risk rules — the friction
    gate still refuses what it refused, and the invariants
    (max_positions 3, max drawdown 15%, max consecutive losses 6)
    are unchanged with the reader measuring."""
    from goldenswing.execution.friction_gate import assess_entry_friction
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    data = runner._reader_measure(
        playbook="order_block", direction=1, entry=4260.0,
        stop=4245.0, zone_d=_ZONE_D,
        alert_id="MT5-order_block-1", birth_tf="H1")
    assert data is not None  # the reader measured
    # Friction: spread / stop distance > 0.10 refuses.
    assert assess_entry_friction(
        entry=4260.0, stop=4245.0, spread_price=2.0).refused is True
    assert assess_entry_friction(
        entry=4260.0, stop=4245.0, spread_price=1.0).refused is False
    assert assess_entry_friction(
        entry=4260.0, stop=4260.0,
        spread_price=1.0).refused is True  # zero stop distance
    assert runner.guards.cfg.max_positions == 3
    assert runner.guards.cfg.max_drawdown_pct == 0.15
    assert runner.guards.cfg.max_consecutive_losses == 6
