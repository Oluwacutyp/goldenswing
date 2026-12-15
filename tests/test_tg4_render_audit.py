"""tg4 render audit: geometry authority, markup nesting/injection,
digit/magnitude bounds, renumbering, timestamps, caps, summary
honesty, bundle member names, desk PNG structure."""
import struct
import unicodedata
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from goldenswing.alerts.bundle import bundle_manifest, member_entry
from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.markup import render_messages, split_text
from goldenswing.alerts.model import (
    Alert,
    build_alert,
    build_alert_text,
    exact_int,
    safe_filename_component,
    single_line_text,
)
from goldenswing.alerts.narrator import narrate
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.alerts.summary import build_daily_summary

_SHA = "a" * 64
_EMPTY_SHA = ("e3b0c44298fc1c149afbf4c8996fb924"
              "27ae41e4649b934ca495991b7852b855")


def _signal(**kw):
    base = {
        "index": 500, "timestamp": datetime(2026, 12, 14, 12,
                                            tzinfo=timezone.utc),
        "direction": 1, "score": 78.0, "kind": "sweep_reversal",
        "is_golden": True, "entry_ref": 2912.0,
        "entry_zone": (2909.0, 2913.0), "invalidation": 2901.0,
        "targets": [2925.0, 2941.0],
        "factors": [("liquidity sweep of sell-side pool @ 2,900.0, "
                     "2 bars ago"),
                    "CHOCH confirms the sweep reversal"],
        "atr": 10.0}
    base.update(kw)
    return SimpleNamespace(**base)


def _alert(**kw):
    base = {
        "alert_id": "XAU500L", "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "sweep_reversal", "score": 78.0,
        "is_golden": True, "entry_ref": 2912.0,
        "entry_zone": (2909.0, 2913.0), "invalidation": 2901.0,
        "targets": [2925.0, 2941.0], "factors": ["real factor"],
        "timestamp": datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
        "bar_index": 500, "atr": 10.0, "forecast_note": None,
        "chart_png": b"\x89PNG-fake", "text": "LONG thesis"}
    base.update(kw)
    return Alert(**base)


def _png(width=2, height=3):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)
                              & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    # Real IDAT: the desk validator (scripts4) rightly refuses a
    # header-only shell — a card must carry image data.  RGB8
    # scanlines: filter byte + 3 bytes/pixel, zlib-compressed.
    raw = b"".join(b"\x00" + b"\x00" * (width * 3)
                   for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


# ------------------------------------------------------------- (1) geometry
def test_legit_long_and_short_signals_pass():
    a = build_alert(_signal())
    assert "LONG" in a.text and "GOLDEN" in a.text
    b = build_alert(_signal(
        direction=-1, entry_zone=(2911.0, 2915.0),
        invalidation=2923.0, targets=[2899.0, 2880.0],
        factors=[("liquidity sweep of buy-side pool @ 2,920.0, "
                  "1 bars ago")]))
    assert "SHORT" in b.text


@pytest.mark.parametrize("kw", [
    {"direction": 0}, {"direction": True}, {"direction": 2},
    {"entry_ref": 0.0}, {"entry_ref": -5.0},
    {"entry_zone": (2913.0, 2909.0)},          # reversed zone
    {"entry_zone": (0.0, 2913.0)},
    {"invalidation": 2920.0},                  # long stop above entry
    {"invalidation": -1.0},
    {"targets": [2900.0]},                     # long target below
    {"targets": [2912.0]},                     # target == entry
    {"targets": [2941.0, 2925.0]},             # not ascending
    {"targets": [2925.0, 2925.0]},             # duplicate leg
    {"direction": -1, "invalidation": 2901.0,
     "targets": [2899.0]},                     # short stop below
    {"direction": -1, "invalidation": 2923.0,
     "targets": [2930.0]},                     # short target above
    {"entry_ref": 1e308}, {"targets": [1e308]},
])
def test_build_alert_wrong_side_geometry_refused(kw):
    with pytest.raises((ValueError, TypeError)):
        build_alert(_signal(**kw))


def test_zero_stop_distance_still_builds_for_downstream_refusal():
    a = build_alert(_signal(invalidation=2912.0))
    assert a.risk_distance() == 0.0


def test_score_range_and_golden_threshold_authoritative():
    for score in (-1.0, 100.1, 1e308):
        a = build_alert(_signal(score=score, is_golden=True))
        assert "score unknown" in a.text
        assert "GOLDEN" not in a.text
        assert a.is_golden is False
    low = build_alert(_signal(score=59.9, is_golden=True))
    assert low.is_golden is False and "GOLDEN" not in low.text
    high = build_alert(_signal(score=60.0, is_golden=False))
    assert high.is_golden is True and "GOLDEN" in high.text
    # direct Alert render: flag cannot override the score either
    assert "GOLDEN" not in build_alert_text(
        _alert(score=10.0, is_golden=True))
    assert "score unknown" in build_alert_text(_alert(score=1e308))


def test_narrator_contradictory_side_factors_dropped_and_flagged():
    out = narrate({"direction": 1, "score": 70, "targets": [2925.0],
                   "factors": [
                       ("liquidity sweep of buy-side pool @ 2,920.0, "
                        "1 bars ago"),
                       "trend-aligned continuation (down)",
                       "short from premium",
                       "selling in discount — penalised",
                       "momentum aligned (-0.7 ATR)",
                       "london killzone"]})
    assert "buy-side pool" not in out
    assert "trend's down" not in out
    assert "short from premium" not in out
    assert "contradict" in out.lower()


def test_narrator_negated_factors_not_claimed():
    for factor in (("no liquidity sweep of sell-side pool @ 2,900.0, "
                    "2 bars ago"),
                   "not trend-aligned continuation (up)",
                   "never above the Ichimoku cloud",
                   "no fresh CHOCH 1 bars ago"):
        out = narrate({"direction": 1, "score": 70,
                       "factors": [factor]})
        assert "Swept" not in out and "continuation" not in out
        assert "above the cloud" not in out
        assert "Fresh CHOCH" not in out


def test_locked_r_negative_unknown():
    n = PositionNotifier(None)
    out = n.on_trail(ticket=1, direction=1, new_stop=2910.0,
                     locked_r=-0.5)
    assert "unknown R" in out and "-0.50R" not in out
    out = n.on_trail(ticket=1, direction=1, new_stop=2910.0,
                     locked_r=0.5)
    assert "0.50R" in out


# ------------------------------------------------------------- (2) markup
def test_markup_code_span_content_is_literal_no_bold_nesting():
    (part,) = render_messages("value `**not bold**` and **bold**")
    assert "<code><b>" not in part
    assert "<code>**not bold**</code>" in part
    assert "<b>bold</b>" in part


def test_dynamic_markers_cannot_inject_markup():
    a = _alert(factors=["**FAKE HEADER** `code`"],
               instrument="XAU**USD**")
    text = build_alert_text(a)
    (part,) = render_messages(text)
    assert "<b>FAKE HEADER</b>" not in part
    assert "<code>code</code>" not in part


def test_markup_strips_bidi_c1_and_line_separators():
    dirty = "a\u202eb\u2066c\x85d\u2028e\u2029f\u061cg"
    (part,) = render_messages(dirty)
    for ch in "\u202e\u2066\x85\u2028\u2029\u061c":
        assert ch not in part
    assert "abcdefg" in part.replace(" ", "")


# ------------------------------------------------- (3) exact_int digit bomb
def test_exact_int_bounded():
    assert exact_int(10 ** 18) == 10 ** 18
    assert exact_int(10 ** 18 + 1) is None
    assert exact_int(10 ** 100000) is None
    assert exact_int(-(10 ** 100000)) is None


def test_digit_bomb_consumers_unknown():
    n = PositionNotifier(None)
    out = n.on_fill(ticket=10 ** 100000, alert_id="A", direction=1,
                    fill_price=2912.0, volume=0.1, stop=2901.0)
    assert "ticket unknown" in out
    out = n.on_close(ticket=1, direction=1, exit_price=2920.0,
                     reason="stop", pnl_money=1.0, r_net=1.0,
                     hold_bars=10 ** 100000)
    assert "held unknown bars" in out
    with pytest.raises((ValueError, TypeError)):
        member_entry("a.txt", size=10 ** 100000, sha256=_SHA)
    with pytest.raises((ValueError, TypeError)):
        build_alert(_signal(index=10 ** 100000))
    out = build_daily_summary(day="2026-12-14", records=[],
                              open_positions=10 ** 100000,
                              alerts_sent=10 ** 100000)
    assert "Open positions: unknown" in out
    assert "alerts sent: unknown" in out


# ---------------------------------------------------- (4) magnitude bounds
def test_huge_magnitude_formatting_bounded_per_field():
    text = build_alert_text(_alert(
        entry_ref=1e308, invalidation=1e307, targets=[1e308],
        entry_zone=(1e308, 1e308), atr=1e308))
    assert "unknown" in text
    assert len(text) < 2000
    assert "1,000,000" not in text
    n = PositionNotifier(None)
    out = n.on_close(ticket=1, direction=1, exit_price=1e308,
                     reason="stop", pnl_money=1e308, r_net=1e308,
                     hold_bars=3)
    assert "unknown" in out and len(out) < 500
    out = n.on_fill(ticket=1, alert_id="A", direction=1,
                    fill_price=-5.0, volume=1e308, stop=0.0)
    assert "unknown" in out


def test_email_score_bounded_and_golden_authoritative():
    s = EmailSender(host="smtp.example.com", recipient="a@b.c")
    subj = str(s.build_message(
        _alert(score=1e308, is_golden=True))["Subject"])
    assert "score unknown" in subj and "GOLDEN" not in subj
    subj = str(s.build_message(
        _alert(score=10.0, is_golden=True))["Subject"])
    assert "GOLDEN" not in subj


def test_narrator_atr_tokens_and_percentiles_capped():
    out = narrate({"direction": 1, "score": 70, "targets": [1e308],
                   "factors": [
                       "displacement 999999999x ATR",
                       "momentum aligned (+999999999 ATR)",
                       "room to next liquidity pool: 999999999x ATR",
                       "volatility compressed (ATR p999)",
                       "Bollinger squeeze (bandwidth p101)"]})
    assert "999999999" not in out
    assert "coiled" not in out and "squeeze" not in out.lower()
    assert len(out) < 400
    ok = narrate({"direction": 1, "score": 70,
                  "factors": ["volatility compressed (ATR p5)"]})
    assert "coiled" in ok


# ------------------------------------------- (5) renumbering / single zone
def test_target_indices_preserved_junk_unknown():
    text = build_alert_text(_alert(targets=[2925.0, "junk", 2941.0]))
    assert "T1 2,925.0" in text
    assert "T2 unknown" in text
    assert "T3 2,941.0" in text
    assert "T2 2,941.0" not in text


def test_single_zone_bound_unknown_not_fabricated():
    text = build_alert_text(_alert(entry_zone=(2909.0,)))
    assert "zone 2,909.0–unknown" in text
    text = build_alert_text(_alert(entry_zone=(2913.0, 2909.0)))
    assert "zone unknown–unknown" in text


# ------------------------------------------------------- (6) timestamps
def test_timestamp_tz_converted_naive_unlabelled_epoch_string_unknown():
    plus2 = timezone(timedelta(hours=2))
    text = build_alert_text(_alert(
        timestamp=datetime(2026, 12, 14, 14, 0, tzinfo=plus2)))
    assert "2026-12-14 12:00 UTC" in text
    text = build_alert_text(_alert(
        timestamp=datetime(2026, 12, 14, 12, 0)))
    assert "2026-12-14 12:00" in text and "12:00 UTC" not in text
    for ts in (1765713600, 1765713600.0, "2026-12-14 12:00 UTC"):
        assert "unknown time" in build_alert_text(_alert(timestamp=ts))


def test_narrator_fresh_age_capped():
    out = narrate({"direction": 1, "score": 70,
                   "factors": ["fresh CHOCH 9999 bars ago"]})
    assert "Fresh CHOCH" not in out
    out = narrate({"direction": 1, "score": 70,
                   "factors": ["fresh CHOCH 2 bars ago"]})
    assert "Fresh CHOCH" in out


# ---------------------------------------------------------------- (7) caps
def test_build_alert_caps():
    with pytest.raises((ValueError, TypeError)):
        build_alert(_signal(targets=[2925.0 + i for i in range(50)]))
    with pytest.raises((ValueError, TypeError)):
        build_alert(_signal(factors=["f"] * 500))
    with pytest.raises((ValueError, TypeError)):
        build_alert(_signal(), chart_png=b"\x89PNG" + b"x" * (21 << 20))


def test_render_caps_targets_and_factors():
    text = build_alert_text(_alert(
        targets=[2925.0 + i for i in range(100)],
        factors=[f"factor {i}" for i in range(200)]))
    assert "T100" not in text
    assert "factor 199" not in text
    assert len(text) < 8000


def test_email_chart_magic_size_and_text_caps():
    s = EmailSender(host="smtp.example.com", recipient="a@b.c")
    with pytest.raises((ValueError, TypeError)):
        s.build_message(_alert(chart_png=b"GIF89a-not-a-png"))
    with pytest.raises((ValueError, TypeError)):
        s.build_message(_alert(
            chart_png=b"\x89PNG" + b"x" * (21 << 20)))
    with pytest.raises((ValueError, TypeError)):
        s.build_message(_alert(text="x" * 500000))
    msg = s.build_message(_alert(chart_png=_png()))
    assert len(list(msg.iter_attachments())) == 1


# -------------------------------------------------------------- (8) summary
_DAY = "2026-12-14"


def _rec(**kw):
    base = {"type": "close", "ts": f"{_DAY}T12:00:00+00:00",
            "pnl_money": 10.0, "r_net": 1.0}
    base.update(kw)
    return base


def test_summary_empty_day_unknown_not_green_zero():
    out = build_daily_summary(day=_DAY, records=[])
    assert "Net: unknown" in out
    assert "🟢" not in out and "+0.00" not in out


def test_summary_future_and_invalid_day_unknown():
    future = (datetime.now(timezone.utc).date()
              + timedelta(days=30)).isoformat()
    out = build_daily_summary(day=future, records=[
        _rec(ts=f"{future}T12:00:00+00:00")])
    assert "unknown" in out.lower() and "🟢" not in out
    for day in ("2026-13-99", "junk", "2026-12-14\nFAKE"):
        out = build_daily_summary(day=day, records=[_rec()])
        assert "unknown" in out.lower()
        assert "\nFAKE" not in out and "🟢" not in out


def test_summary_ts_fallback_and_epoch_unknown():
    out = build_daily_summary(day=_DAY, records=[
        _rec(ts="junk", timestamp=f"{_DAY}T12:00:00+00:00")])
    assert "Trades closed: 1" in out
    out = build_daily_summary(day=_DAY, records=[_rec(ts=1765713600)])
    assert "Trades closed: 0" in out


def test_summary_partial_icon_winrate_and_breakeven():
    out = build_daily_summary(day=_DAY, records=[
        _rec(pnl_money=10.0), _rec(pnl_money=None, r_net=None)])
    assert "🟢" not in out.splitlines()[2]
    assert "partial" in out.lower()
    wr = [ln for ln in out.splitlines() if "Win rate" in ln]
    assert not wr or "partial" in wr[0].lower()
    out = build_daily_summary(day=_DAY, records=[
        _rec(pnl_money=0.0, r_net=0.0), _rec(pnl_money=10.0)])
    assert "1W / 0L" in out and "BE" in out
    assert "Win rate today: 50%" in out
    out = build_daily_summary(day=_DAY, records=[
        _rec(pnl_money=0.0, r_net=0.0)])
    assert "🟢" not in out and "0W" in out


# --------------------------------------------------------------- (9) bundle
@pytest.mark.parametrize("name", [
    "CON", "con.txt", "PRN", "AUX.md", "NUL", "COM1", "lpt9.txt",
    "a/CON.txt", "file.txt:ads", "a/b:c", "name.", "name ",
    "a/name./b", "a/name /b", "x" * 300, "a/" * 600 + "b",
])
def test_bundle_windows_reserved_ads_trailing_refused(name):
    with pytest.raises((ValueError, TypeError)):
        member_entry(name, size=1, sha256=_SHA)


def test_bundle_nfc_casefold_duplicates_and_prefix_conflicts():
    composed = unicodedata.normalize("NFC", "café.txt")
    decomposed = unicodedata.normalize("NFD", "café.txt")
    m1 = {"name": composed, "size": 1, "sha256": _SHA}
    m2 = {"name": decomposed, "size": 1, "sha256": _SHA}
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([m1, m2], created_by="gs")
    for names in (["a", "a/b.txt"], ["a/b.txt", "a"],
                  ["a/", "a"], ["Dir/x.txt", "dir/y.txt", "DIR"]):
        members = [{"name": n, "size": 0 if n.endswith("/") else 1,
                    "sha256": _EMPTY_SHA if n.endswith("/") else _SHA,
                    "is_dir": n.endswith("/")} for n in names]
        with pytest.raises((ValueError, TypeError)):
            bundle_manifest(members, created_by="gs")


def test_bundle_dir_size_created_bounds_and_caps():
    with pytest.raises((ValueError, TypeError)):
        member_entry("d/", size=5, sha256=_SHA, is_dir=True)
    ok = member_entry("d/", size=0, sha256=_EMPTY_SHA, is_dir=True)
    assert ok["is_dir"] is True
    for created in (-1.0, 1e308, 99999999999.0):
        with pytest.raises((ValueError, TypeError)):
            bundle_manifest([], created_by="gs", created_at=created)
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([], created_by="x" * 500)
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([], created_by="gs", kind="x" * 500)
    out = bundle_manifest([], created_by="gs", created_at=1765713600.0)
    assert out["created_at"] == 1765713600.0


# ----------------------------------------------------------- (10) desk bundle
def test_desk_png_structure_ihdr_iend(tmp_path):
    today = datetime.now(timezone.utc).date().isoformat()
    path, _ = build_desk_bundle(out_dir=tmp_path, day=today,
                                png=_png(), caption="cap")
    assert path.exists()
    for bad in (b"\x89PNG", b"\x89PNG\r\n\x1a\njunkjunk",
                _png()[:-12], _png() + b"trailing",
                _png(width=0)):
        with pytest.raises((ValueError, TypeError)):
            build_desk_bundle(out_dir=tmp_path, day=today, png=bad,
                              caption="cap")


def test_desk_ancient_day_and_symlinked_out_dir_refused(tmp_path):
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(out_dir=tmp_path, day="2000-01-01",
                          png=_png(), caption="cap")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    today = datetime.now(timezone.utc).date().isoformat()
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(out_dir=link, day=today, png=_png(),
                          caption="cap")
    assert list(real.iterdir()) == []


# ---------------------------------------------------- (11) limit / filename
def test_markup_limit_exact_int_and_capped():
    parts = render_messages("word " * 3000, limit=10 ** 30)
    assert all(len(p) <= 4096 for p in parts)
    parts = render_messages("word " * 3000, limit=4096.9)
    assert all(len(p) <= 4096 for p in parts)
    parts = split_text("x" * 9000, limit=10 ** 30)
    assert all(len(p) <= 4096 for p in parts)
    assert "".join(parts) == "x" * 9000


def test_single_line_limit_zero_and_safe_filename_max_len():
    assert single_line_text("hello", "", 0) == ""
    assert single_line_text("hello", "", -3) == ""
    assert len(single_line_text("hello world", "", 5)) <= 5
    for max_len in (1, 3, 5, 8, 20):
        out = safe_filename_component("a" * 200, "alert", max_len)
        assert 0 < len(out) <= max_len
        out = safe_filename_component("!!!", "alert", max_len)
        assert 0 < len(out) <= max_len
        out = safe_filename_component("", "alert", max_len)
        assert 0 < len(out) <= max_len
