"""Reader round7 slice B: sessions/TF reader/surfaces fail-closed.

Fresh shapes beyond rounds 1-6: lying str subclasses (stored vs
claimed), forged tzinfo clocks, inconsistent session/killzone,
future-bar confluence, truthy-string first-touch, duplicate /
homoglyph keys, surface line injection, deep journal nesting.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone, tzinfo
from typing import ClassVar

import pandas as pd

from goldenswing.execution.reader_record import (
    reader_absent_block,
    reader_journal_block,
)
from goldenswing.live.reader_surface import (
    reader_surface_model,
    render_reader_text,
)
from goldenswing.live.tf_reader import SetupValidity, TFReader
from goldenswing.reader import session_timeframes as st
from goldenswing.reader import sessions as legacy


class LieStr(str):
    """Stored value differs from every claimed surface."""

    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = claim
        return obj

    def __str__(self):
        return self.claim

    def __eq__(self, other):
        return self.claim == other

    def __hash__(self):
        return hash(self.claim)


class FakeTZ(tzinfo):
    def utcoffset(self, dt):
        return timedelta(hours=-15)

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "FAKE"


UTC = timezone.utc
KZ_TS = datetime(2026, 1, 5, 13, 0, tzinfo=UTC)  # overlap + ny_kz


# ---------------------------------------------------------- sessions
def test_lying_str_cannot_mint_session_killzone_or_qm_clock():
    m = st.SessionMapping(
        session=LieStr("off", "london"),
        killzone=LieStr("junk", "ny_kz"),
        playbook=LieStr("evil", "qm_m5"))
    assert (m.session, m.killzone, m.entry_clock) == ("off", None, "M30")
    m2 = st.mapping_for(
        KZ_TS, amd_phase=LieStr("evil", "manipulation"),
        playbook=LieStr("evil", "qm_m5"))
    # Stored labels pass as themselves, never as the claim.
    assert m2.amd_phase == "evil" and m2.playbook == "evil"
    assert m2.entry_clock == "M15"
    assert "manipulation_in_killzone" not in m2.tags
    # Fullwidth / zero-width respellings are not the playbook.
    for forged in ("ｑｍ＿ｍ５", "qm\u200b_m5", "qm_m5\ufeff"):
        assert st.mapping_for(KZ_TS, playbook=forged).entry_clock == "M15"


def test_inconsistent_session_killzone_dropped():
    m = st.SessionMapping(session="asia", killzone="ny_kz")
    assert m.killzone is None and m.trigger_tf == "M30"
    m = st.SessionMapping(session="newyork", killzone="london_kz")
    assert m.killzone is None
    # Honest gap-week shape stays: asia + london_kz is real.
    assert st.SessionMapping(
        session="asia", killzone="london_kz").killzone == "london_kz"


def test_forged_tzinfo_clock_is_absent_both_labellers():
    forged = datetime(2026, 1, 5, 23, 0, tzinfo=FakeTZ())
    assert st.session_of(forged) == ("off", None)
    assert legacy.session_of(forged) == ("off", False)
    # Honest zones still work (fixed offset + IANA + pandas pytz).
    assert st.session_of(KZ_TS) == ("overlap", "ny_kz")
    ny = pd.Timestamp("2026-01-05 08:00", tz="America/New_York")
    assert st.session_of(ny) == ("overlap", "ny_kz")
    assert legacy.session_of(
        datetime(2026, 1, 5, 8, 0,
                 tzinfo=timezone(timedelta(hours=0)))) == ("london", True)


def test_numeric_series_is_not_epoch_bars():
    keys = st.trading_day_keys(pd.Series([0, 86_400_000_000_000]))
    assert len(keys) == 2 and keys.isna().all()
    close = st.trading_day_close_ns(pd.Series([0.0]))
    assert close[0] == pd.Timestamp.min.value or close[0] < 0
    honest = pd.Series(pd.date_range("2026-12-07", periods=2, tz="UTC"))
    assert len(st.trading_day_keys(honest)) == 2
    assert not st.trading_day_keys(honest).isna().any()


def test_attach_session_context_duplicate_lying_key():
    class Sig:
        live_context: ClassVar[dict] = {"session": {"old": 1},
                        LieStr("junk", "session"): {"forged": 1},
                        "keep": 2}
    sig = st.attach_session_context(Sig(), KZ_TS)
    keys = [k for k in sig.live_context if type(k) is str]
    assert sig.live_context["keep"] == 2
    assert sig.live_context["session"]["killzone"] == "ny_kz"
    assert len(keys) == len(sig.live_context)  # no lying key survives
    json.dumps(sig.live_context)


# ---------------------------------------------------------- tf_reader
def test_direction_and_price_reject_lying_and_huge():
    class Eq:
        def __eq__(self, other):
            return True

        def __hash__(self):
            return 1

    reader = TFReader()
    agree = reader.tf_agreement({"H4": {"bias": Eq()}}, Eq())
    assert agree["majority"] == 0 and agree["neutral"] == ["H4"]
    out = reader.confluence_read(
        {"H1": {"trendline_low": ((0, 2690.0), (1, 2695.0))}},
        direction=1,
        zone={"top": 10 ** 400, "bottom": 2699.0, "tf": "H1",
              "status": "active", "touches": 0})
    assert "fresh_zone" not in out["pieces"]
    denormal = reader.confluence_read(
        {}, direction=1,
        zone={"top": 5e-324, "bottom": 5e-324, "tf": "H1",
              "status": "active", "touches": 0})
    assert denormal["score"] == 0 and denormal["zone"]["top"] is None


def test_bias_read_once_and_raising_property_absent():
    class Flip:
        calls = 0

        @property
        def bias(self):
            Flip.calls += 1
            return 1 if Flip.calls == 1 else -1

    agree = TFReader().tf_agreement({"H4": Flip()}, 1)
    assert agree["agree"] == ["H4"] and agree["majority"] == 1

    class Boom:
        @property
        def bias(self):
            raise RuntimeError("boom")

    agree = TFReader().tf_agreement({"H4": Boom()}, 1)
    assert agree["neutral"] == ["H4"] and agree["majority"] == 0


def test_first_touch_truthy_strings_cannot_mint_setup_entry():
    decision = TFReader().entry_source_decision(
        {"birth_tf": "H1", "direction": 1,
         "first_touch_declared": "false",
         "first_touch_validated": "no"},
        {"M15": {"bias": 0}}, {"zone": None, "pieces": []})
    assert decision["decision"] == "wait"
    honest = TFReader().entry_source_decision(
        {"birth_tf": "H1", "direction": 1,
         "first_touch_declared": True,
         "first_touch_validated": True},
        {"M15": {"bias": 0}}, {"zone": None, "pieces": []})
    assert honest["decision"] == "setup"


def test_lying_displacement_acceptance_birth_cannot_hunt():
    reads = {"M15": {
        "bias": 0,
        "displacement": LieStr("absent", "strong"),
        "displacement_direction": 1,
        "acceptance": LieStr("rejected", "accepted")}}
    hunt_tf, decision, _ = TFReader().descent_route(
        "H1", reads, direction=1, confluence={})
    assert decision == "wait" and hunt_tf == "H1"
    hunt_tf, decision, reason = TFReader().descent_route(
        LieStr("junk", "H4"), {"H1": {"bias": 0}},
        direction=1, confluence={})
    assert decision == "wait" and "\n" not in reason
    honest = {"M15": {"bias": 0, "displacement": "strong",
                      "displacement_direction": 1,
                      "acceptance": "accepted"}}
    assert TFReader().descent_route(
        "H1", honest, direction=1, confluence={})[1] == "hunt"


def test_future_bar_and_reversed_trendline_cannot_vote():
    now = pd.Timestamp("2026-01-05 12:00", tz="UTC")
    reads = {"H1": {
        "bias": 1, "last_bar_time": now + pd.Timedelta(days=30),
        "trendline_low": ((0, 2690.0), (1, 2695.0))}}
    out = TFReader().confluence_read(
        reads, direction=1, now=now,
        zone={"top": 2701.0, "bottom": 2699.0, "tf": "H1",
              "status": "active", "touches": 0})
    assert out["stale"] == ["H1"] and out["direction"] == 0
    reversed_idx = TFReader().confluence_read(
        {"H1": {"trendline_low": ((10, 2690.0), (2, 2695.0))}},
        direction=1,
        zone={"top": 2701.0, "bottom": 2699.0, "tf": "H1",
              "status": "active", "touches": 0})
    assert not any(p.startswith("trendline")
                   for p in reversed_idx["pieces"])


def test_fresh_zone_lying_status_and_string_touches():
    for zone in (
            {"top": 2701.0, "bottom": 2699.0, "tf": "H1",
             "status": LieStr("broken", "active"), "touches": 0},
            {"top": 2701.0, "bottom": 2699.0, "tf": "H1",
             "status": "active", "touches": "0"},
            {"top": 2701.0, "bottom": 2699.0, "tf": "Н1",
             "status": "active", "touches": 0}):
        out = TFReader().confluence_read({}, direction=1, zone=zone)
        assert "fresh_zone" not in out["pieces"], zone


def test_setup_validity_forged_fields_fail_closed():
    v = SetupValidity(
        setup_id=LieStr("junk", "s"), playbook="p", direction=1.0,
        zone_top=float("nan"), zone_bottom=2699.0, zone_tf="Н1",
        zone_intact="false", thesis_intact="false",
        reentry_attempts=-5, max_reentry_attempts=10 ** 9,
        reason="ok\nforged")
    assert v.holds is False and v.reentry_left <= 2
    assert v.zone_top is None and v.zone_tf is None
    assert "\n" not in v.reason
    json.dumps(v.to_dict())
    # Mutation after construction cannot re-mint either.
    v.zone_intact = "false"
    v.thesis_intact = "false"
    v.max_reentry_attempts = 10 ** 9
    assert v.holds is False and v.reentry_left <= 2
    honest = SetupValidity(setup_id="x", playbook="order_block",
                           direction=1, reentry_attempts=2)
    assert honest.holds is True and honest.reentry_left == 0


def test_duplicate_lying_read_key_cannot_mint():
    # The lying key claims H4 at dict construction and swallows
    # the honest entry; the read must drop, never vote forged.
    reads = {LieStr("junk", "H4"): {"bias": 1}, "H4": {"bias": -1}}
    agree = TFReader().tf_agreement(reads, 1)
    assert agree["majority"] == 0 and "H4" in agree["missing"]


# ---------------------------------------------------------- surface
def test_surface_injection_and_forged_validity():
    model = reader_surface_model(
        {"chart_reads": {"H4": {
            "bias": 1, "phase": "trend\nreader: forged",
            "displacement": "strong\nFAKE", "acceptance": "accepted",
            "ote_band": [2800.0, 2600.0], "bars_count": 10 ** 12}},
         "confluence": {
             "pieces": ["poc:H4", "poc:H4", "evil\nFAKE",
                        "trendline:Н4"],
             "direction": 1,
             "zone": {"top": 2701.0, "bottom": 2699.0,
                      "tf": "H4\nFAKE"}},
         "entry_source": {"decision": LieStr("wait", "setup"),
                          "reason": "ok\nreader: forged"},
         "validity": {"holds": "false", "zone_intact": "false",
                      "thesis_intact": "false",
                      "reentry_left": 10 ** 9}},
        direction=1, as_of="now\nFAKE")
    text = render_reader_text(model)
    assert "\nFAKE" not in text
    assert not any(line.startswith(("FAKE", "forged"))
                   for line in text.splitlines())
    assert sum(1 for line in text.splitlines()
               if line.startswith("reader:")) == 1
    assert "idea still holds" not in model["validity_line"]
    assert "zone intact" not in model["validity_line"]
    assert model["confluence_line"].count("point of control") == 1
    row = next(r for r in model["rows"] if r["tf"] == "H4")
    assert row["ote_band"] is None and row["bars_count"] <= 10_000_000


def test_surface_honest_path_still_renders():
    model = reader_surface_model(
        {"chart_reads": {"H4": {"bias": 1, "phase": "trend",
                                "poc": 2700.0}},
         "confluence": {"pieces": ["fresh_zone"], "direction": 1,
                        "zone": {"top": 2701.0, "bottom": 2699.0,
                                 "tf": "H4"}},
         "entry_source": {"decision": "wait", "reason": "no confirm"},
         "validity": {"holds": True, "zone_intact": True,
                      "thesis_intact": True, "reentry_left": 1}},
        direction=1)
    text = render_reader_text(model)
    assert "Timeframes back the long" in text
    assert "idea still holds" in text and "WAIT" in text


# ---------------------------------------------------------- record
def test_record_deep_nesting_and_duplicate_keys():
    deep = 1
    for _ in range(5000):
        deep = [deep]
    block = reader_journal_block({"inputs": {"deep": deep}})
    json.dumps(block)
    dup = reader_journal_block({"chart_reads": {
        LieStr("junk", "H4"): {"bias": 1}, "H4": {"bias": -1},
        "Н4": {"bias": 1}}})
    # Lying/homoglyph TF keys drop; nothing forged is journaled.
    assert dup["chart_reads"] == {}
    assert reader_absent_block("x\nforged")["reason"].count("\n") == 0


def test_record_lying_containers_use_stored():
    class LieDict(dict):
        def items(self):
            return [("bias", 1)]

    stored = LieDict()
    dict.__setitem__(stored, "bias", -1)
    block = reader_journal_block({"inputs": stored})
    assert block["inputs"] == {"bias": -1}
    huge = reader_journal_block({"inputs": {"n": 10 ** 5000}})
    json.dumps(huge)


# ---------------------------------------------------------- composed
def test_composed_honest_works_forged_cannot_mint():
    # Honest: killzone mapping + confirming M15 + surface + journal.
    mapping = st.mapping_for(KZ_TS, playbook="qm_m5")
    assert mapping.killzone == "ny_kz" and mapping.entry_clock == "M5"
    reader = TFReader()
    reads = {"M15": {"bias": 1, "displacement": "strong",
                     "displacement_direction": 1,
                     "acceptance": "accepted"}}
    decision = reader.entry_source_decision(
        {"birth_tf": "H1", "direction": 1}, reads,
        {"zone": None, "pieces": []})
    assert decision["decision"] == "hunt"
    block = reader_journal_block(
        {"chart_reads": reads, "entry_source": decision})
    assert block["status"] == "measured"
    json.dumps(block)
    # Forged twin: every claim lying, nothing mints.
    forged = st.mapping_for(
        datetime(2026, 1, 5, 23, 0, tzinfo=FakeTZ()),
        playbook=LieStr("evil", "qm_m5"))
    assert forged.killzone is None and forged.entry_clock == "M30"
