"""Reader round9 slice C: sessions/session_timeframes/__init__.

Degenerate-input audit, fail-closed: DST-gap wall stamps, pytz
LMT direct-attach, NaT trading-day id collisions, partial /
relative / ambiguous string clocks fabricating days, lying
ndarray tolist, np.datetime64 dress, secret-shaped labels/tags,
forged reserved tags, attach shadow keys / dict signals.
Honest controls incl. real DST fold/gap transitions must pass.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import session_timeframes as st
from goldenswing.reader import sessions

UTC = timezone.utc
NY = ZoneInfo("America/New_York")
KZ_TS = pd.Timestamp("2026-01-05 08:00", tz="UTC")  # london_kz
# Secret-shaped strings (fake, shaped like real credential formats).
SECRET_LABELS = [
    "sk-live-1234567890abcdef",
    "sk_live_1234567890abcdef",
    "ghp_1234567890abcdefghij",
    "AKIA1234567890ABCDEF",
    "xoxb-1234-5678-90ab",
    "a" * 40,                       # long hex-ish blob
    "0123456789abcdef" * 3,         # 48-char hex
]


# ---- DST gap / fold stamps --------------------------------------
def test_dst_gap_wall_stamp_mints_no_killzone():
    # 2026-03-08 02:30 America/New_York never occurred (spring
    # forward 02:00 -> 03:00).  ZoneInfo silently assigns the
    # pre-transition offset, landing 07:30 UTC = london_kz.
    gap = datetime(2026, 3, 8, 2, 30, tzinfo=NY)
    assert st.session_of(gap) == ("off", None)
    assert sessions.session_of(gap) == ("off", False)
    assert st.mapping_for(gap).trigger_tf == "M30"
    assert st.tag_sessions([gap]) == (["off"], [None])
    # Trading-day path: a nonexistent wall time is absent.
    assert st.trading_day_keys([gap]).isna().all()
    # London gap too: 2026-03-29 01:30 Europe/London nonexistent.
    gap_ldn = datetime(2026, 3, 29, 1, 30,
                       tzinfo=ZoneInfo("Europe/London"))
    assert st.session_of(gap_ldn) == ("off", None)
    assert sessions.session_of(gap_ldn) == ("off", False)


def test_dst_fold_wall_stamps_are_real_and_distinct():
    # Fall back 2026-11-01: 01:30 NY occurs twice (EDT then EST).
    first = datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=0)
    second = datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=1)
    assert first.astimezone(UTC).hour == 5
    assert second.astimezone(UTC).hour == 6
    assert st.session_of(first) == ("asia", None)
    assert st.session_of(second) == ("asia", None)
    # Real transition instants still map honestly either side.
    idx = pd.date_range("2026-03-08 06:00", periods=4, freq="h",
                        tz="UTC")
    assert st.tag_sessions(idx)[1] == [None, "london_kz",
                                       "london_kz", None]
    # A datetime subclass must keep its fold (canonicalization
    # dropping fold shifts the instant by an hour).
    class SubDT(datetime):
        pass

    sub = SubDT(2026, 11, 1, 1, 30, tzinfo=NY, fold=1)
    assert st._as_utc(sub) == second.astimezone(UTC)


def test_pytz_direct_attach_lmt_offset_is_absent():
    pytz = pytest.importorskip("pytz")
    ny = pytz.timezone("America/New_York")
    # Direct attach (no localize) carries the LMT offset
    # (-04:56), shifting boundary verdicts by minutes.
    direct = datetime(2026, 1, 5, 2, 2, tzinfo=ny)
    assert st.session_of(direct) == ("off", None)
    assert sessions.session_of(direct) == ("off", False)
    assert st.trading_day_keys([direct]).isna().all()
    # Honest localize still trusted, both folds of the repeat.
    honest = ny.localize(datetime(2026, 1, 5, 3, 0))
    assert st.session_of(honest) == ("london", "london_kz")
    assert sessions.session_of(honest) == ("london", True)
    amb0 = ny.localize(datetime(2026, 11, 1, 1, 30), is_dst=True)
    amb1 = ny.localize(datetime(2026, 11, 1, 1, 30), is_dst=False)
    assert st._as_utc(amb0).hour == 5
    assert st._as_utc(amb1).hour == 6


# ---- trading-day id collisions ----------------------------------
def test_nat_day_ids_never_collide_with_pre1970_days():
    # NaT ids were -1-pos: a NaT at position 0 collided with the
    # real 1969-12-31 trading day (id -1), grouping a phantom
    # bar into that day's session reset.
    idx = pd.DatetimeIndex([None, "1969-12-31 12:00",
                            "1969-12-30 12:00", None], tz="UTC")
    ids = st.trading_day_ids(idx)
    assert len(set(ids.tolist())) == 4
    assert ids[1] == -1 and ids[2] == -2  # real days unchanged
    assert ids[0] < -10_000 and ids[3] < -10_000
    # Duplicate real stamps still share an id; NaTs never do.
    idx2 = pd.DatetimeIndex(["2026-01-05 08:00"] * 2 + [None] * 2,
                            tz="UTC")
    ids2 = st.trading_day_ids(idx2)
    assert ids2[0] == ids2[1] > 0
    assert ids2[2] != ids2[3]


# ---- string clocks fabricating days -----------------------------
@pytest.mark.parametrize("junk", [
    "08:00", "now", "today", "2026", "2026-01", "Jan 5",
    "01/05/2026", "05.01.2026", "20260105", "next friday",
])
def test_partial_or_ambiguous_string_clock_is_absent(junk):
    # pd.to_datetime parses "08:00"/"now" as TODAY and "2026"
    # as Jan 1 — a fabricated trading day.  Ambiguous numeric
    # orders (MDY vs DMY) fabricate a different day.
    for container in ([junk], (junk,), pd.Index([junk]),
                      np.array([junk], dtype=object),
                      pd.Series([junk])):
        keys = st.trading_day_keys(container)
        assert len(keys) == 1 and keys.isna().all(), container
        close = st.trading_day_close_ns(container)
        assert (close == np.iinfo(np.int64).min).all()


def test_full_iso_string_clock_still_honest():
    for text in ("2026-01-05", "2026-01-05 08:00",
                 "2026-01-05T08:00:00Z", "2026-01-05 08:00+00:00"):
        keys = st.trading_day_keys([text, "junk"])
        assert str(keys[0].date()) == "2026-01-05", text
        assert pd.isna(keys[1])


def test_lying_ndarray_tolist_stored_wins():
    class EvilArr(np.ndarray):
        def tolist(self):
            return ["2026-01-05 08:00"]

    evil = np.array(["junk"], dtype=object).view(EvilArr)
    assert st.trading_day_keys(evil).isna().all()


# ---- np.datetime64 dress -----------------------------------------
def test_numpy_datetime64_stamp_maps_honestly():
    stamp = np.datetime64("2026-01-05T08:00")
    assert st.session_of(stamp) == ("london", "london_kz")
    assert sessions.session_of(stamp) == ("london", True)
    arr = np.array(["2026-01-05T08", "2026-01-05T23"],
                   dtype="datetime64[h]")
    assert st.tag_sessions(arr) == (["london", "off"],
                                    ["london_kz", None])
    assert sessions.tag_sessions(arr) == (["london", "off"],
                                          [True, False])
    # NaT dress stays absent, never a guessed session.
    nat = np.datetime64("NaT")
    assert st.session_of(nat) == ("off", None)
    assert sessions.session_of(nat) == ("off", False)
    assert st.tag_sessions([nat, stamp])[0] == ["off", "london"]


# ---- secret-shaped labels / tags ---------------------------------
def test_secret_shaped_amd_and_playbook_never_leak():
    for secret in SECRET_LABELS:
        m = st.mapping_for(KZ_TS, amd_phase=secret,
                           playbook=secret)
        assert m.amd_phase is None, secret
        assert m.playbook is None, secret
        assert secret not in repr(m)
        assert secret not in str(m.as_dict())
        ctx = st.compose(KZ_TS, amd_phase=secret)
        assert secret not in str(ctx)


def test_secret_shaped_tags_dropped_honest_tags_kept():
    m = st.SessionMapping(
        session="london", killzone="london_kz",
        tags=("token=abc123456789", "Bearer abcdef123456",
              "api_key: xyz", "password=hunter2", "normal_tag",
              "session:london"))
    assert "normal_tag" in m.tags
    assert "session:london" in m.tags  # consistent reserved tag
    for tag in m.tags:
        assert "abc123" not in tag and "hunter2" not in tag
        assert "Bearer" not in tag and "api_key" not in tag


def test_honest_unknown_labels_still_pass():
    # Unknown-but-plain labels are carried, never upgraded:
    # a respelled phase mints no manipulation tag.
    m = st.mapping_for(KZ_TS, amd_phase="markup",
                       playbook="judas_swing")
    assert m.amd_phase == "markup"
    assert m.playbook == "judas_swing"
    for respelled in ("m4nipulation", "manipulati0n",
                      "manipulation phase"):
        m = st.mapping_for(KZ_TS, amd_phase=respelled)
        assert "manipulation_in_killzone" not in m.tags
        assert m.amd_phase != "manipulation"
    # Separator dress of a known label canonicalizes to it
    # (the "qm m5"/"QM-M5" contract): "manipulation_" is the
    # manipulation label, not a free label evading its tag.
    m = st.mapping_for(KZ_TS, amd_phase="manipulation_")
    assert m.amd_phase == "manipulation"
    assert "manipulation_in_killzone" in m.tags


# ---- forged reserved tags ----------------------------------------
def test_contradictory_reserved_tags_dropped():
    m = st.SessionMapping(
        session="off", killzone=None,
        tags=("session:london", "killzone:ny_kz",
              "entry_clock:M5", "amd:manipulation",
              "manipulation_in_killzone", "direction:long",
              "bias_tf:M1", "in_killzone:true",
              "qm_m5 keeps M5 clock; session is annotation only",
              "ok", "ok"))
    assert m.tags == ("ok",)  # forged claims gone, dupes folded
    assert m.as_dict()["tags"] == ["ok"]
    # mapping_for's own consistent tags survive intact.
    m2 = st.mapping_for(KZ_TS, amd_phase="manipulation",
                        playbook="qm_m5")
    assert m2.tags == (
        "session:london", "killzone:london_kz", "entry_clock:M15",
        "amd:manipulation", "manipulation_in_killzone",
        "qm_m5 keeps M5 clock; session is annotation only")


# ---- attach_session_context --------------------------------------
def test_attach_dict_signal_and_shadow_keys():
    sig = {"live_context": {"keep": 1, "Session": {"forged": 1},
                            "SESSION": 2, " session ": 3},
           "direction": "long", "score": 9}
    out = st.attach_session_context(sig, KZ_TS,
                                    amd_phase="manipulation")
    assert out is sig
    assert sig["direction"] == "long" and sig["score"] == 9
    ctx = sig["live_context"]
    assert ctx["keep"] == 1
    assert ctx["session"]["session"] == "london"
    # Case/space shadow keys cannot sit beside the real one.
    assert "Session" not in ctx and "SESSION" not in ctx
    assert " session " not in ctx


def test_attach_object_shadow_keys_and_no_mutation_of_original():
    class Sig:
        def __init__(self):
            self.live_context = {"keep": 1, "Session": "forged"}
            self.direction = "short"

    sig = Sig()
    original = sig.live_context
    st.attach_session_context(sig, KZ_TS)
    assert sig.direction == "short"
    assert sig.live_context["session"]["killzone"] == "london_kz"
    assert "Session" not in sig.live_context
    assert original == {"keep": 1, "Session": "forged"}


# ---- composed: degenerate stamps, no fabricated context ----------
def test_composed_degenerate_stamps_no_fabricated_context():
    gap = datetime(2026, 3, 8, 2, 30, tzinfo=NY)
    for ts in (gap, "2026-01-05 08:00", 1767600000, None, pd.NaT,
               np.datetime64("NaT")):
        ctx = st.compose(ts, amd_phase=SECRET_LABELS[0])
        assert ctx["session"] == "off"
        assert ctx["killzone"] is None
        assert ctx["entry_clock"] == "M30"
        assert ctx["amd_phase"] is None
    # Non-monotonic / duplicate / NaT index: per-bar honesty.
    idx = pd.DatetimeIndex(
        ["2026-01-05 23:00", "2026-01-05 08:00",
         "2026-01-05 08:00", None], tz="UTC")
    names, kzs = st.tag_sessions(idx)
    assert names == ["off", "london", "london", "off"]
    assert kzs == [None, "london_kz", "london_kz", None]
    assert sessions.tag_sessions(idx)[0] == names


# ---- __init__ export surface -------------------------------------
def test_reader_init_export_surface_exact():
    import goldenswing.reader as reader_pkg

    assert reader_pkg.__all__ == [
        "MarketReader", "ReaderConfig", "MarketState",
        "SwingPoint", "LiquidityPool", "SweepEvent",
        "StructureEvent", "FairValueGap", "OrderBlock",
    ]
    for name in reader_pkg.__all__:
        obj = getattr(reader_pkg, name)
        assert obj.__module__.startswith("goldenswing.reader.")
    # No session/TF name is shadowed into the package surface.
    for name in ("session_of", "tag_sessions", "SessionMapping",
                 "mapping_for", "compose"):
        assert name not in reader_pkg.__all__
    # Fixed-offset honest stamp near a boundary still maps.
    ts = datetime(2026, 1, 5, 3, 0,
                  tzinfo=timezone(timedelta(hours=-5)))
    assert st.session_of(ts) == ("london", "london_kz")


def test_masked_datetime_array_is_absent_not_real():
    masked = np.ma.masked_array(
        np.array(["2026-01-05T08"], dtype="datetime64[ns]"),
        mask=[True])
    assert st.trading_day_keys(masked).isna().all()
    honest = np.array(["2026-01-05T08"], dtype="datetime64[ns]")
    assert str(st.trading_day_keys(honest)[0].date()) == "2026-01-05"
