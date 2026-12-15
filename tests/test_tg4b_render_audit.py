"""tg4b render/model audit (slice C): invisible-format injection,
empty-is-unknown, nested header bold, fabricated geometry/R/PnL,
duplicate contradictory narration, journal/bundle structural junk,
desk PNG/stats consistency, position wrong-side/sign honesty."""
import math
import struct
import zlib
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from goldenswing.alerts.bundle import bundle_manifest, file_member
from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.alerts.markup import (
    caption_parts,
    render_html,
    render_messages,
    split_text,
)
from goldenswing.alerts.model import (
    Alert,
    build_alert_text,
    clean_multiline_text,
    make_alert_id,
    safe_filename_component,
)
from goldenswing.alerts.narrator import narrate
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.alerts.summary import build_daily_summary

_SHA = "a" * 64
_DAY = "2026-12-14"


def _alert(**kw):
    base = {
        "alert_id": "XAU500L", "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "sweep_reversal", "score": 78.0,
        "is_golden": True, "entry_ref": 2912.0,
        "entry_zone": (2909.0, 2913.0), "invalidation": 2901.0,
        "targets": [2925.0, 2941.0], "factors": ["real factor"],
        "timestamp": datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
        "bar_index": 500, "atr": 10.0, "forecast_note": None,
        "chart_png": b"", "text": ""}
    base.update(kw)
    return Alert(**base)


def _png(width=2, height=3, *, ihdr_tail=(8, 2, 0, 0, 0),
         idat=None, extra_chunks=()):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)
                              & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", width, height, *ihdr_tail)
    if idat is None:
        raw = b"".join(b"\x00" + b"\x00" * (width * 3)
                       for _ in range(height))
        idat = zlib.compress(raw)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + b"".join(chunk(k, d) for k, d in extra_chunks)
            + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- markup
@pytest.mark.parametrize("ch", [
    "\u200b", "\u2060", "\u2061", "\u2064", "\u206a", "\u206f",
    "\U000e0001", "\U000e0041", "\u034f", "\u3164", "\uffa0",
    "\u2800", "\u115f"])
def test_markup_strips_invisible_format_and_tag_chars(ch):
    out = render_messages(f"TAKE{ch}filled")
    assert ch not in "".join(out)


def test_markup_line_separators_do_not_join_words():
    for dirty in ("alpha\rbeta", "alpha\r\nbeta"):
        out = "\n".join(render_messages(dirty))
        assert "alphabeta" not in out
        assert "alpha" in out and "beta" in out


def test_empty_render_is_no_message_not_empty_success():
    assert render_messages("") == []
    assert render_messages("\x00\u202e") == []
    assert split_text("") == [""]   # legacy lossless chunk contract
    with pytest.raises(ValueError):
        render_html("")
    assert caption_parts("") == ("", None)
    # Whitespace content is still content, never silently dropped.
    assert render_messages("  ") == ["  "]


def test_header_bold_span_not_nested_bold():
    out = render_messages("📊 **Status** now")[0]
    assert "<b><b>" not in out and "</b></b>" not in out
    assert out.count("<b>") == out.count("</b>") == 1


# ----------------------------------------------------------------- model
def test_safe_filename_fallback_cannot_escape():
    for fallback in ("../../etc/passwd", "../x", "/abs/path", ".."):
        out = safe_filename_component("", fallback=fallback)
        assert "/" not in out and "\\" not in out
        assert out not in ("", ".", "..")
    out = safe_filename_component("!!!", fallback="../x")
    assert "/" not in out


def test_make_alert_id_junk_index_not_fabricated_zero():
    real_zero = make_alert_id("XAUUSD", 0, 1)
    for junk in (True, "junk", 1.5, None, 10 ** 30):
        assert make_alert_id("XAUUSD", junk, 1) != real_zero


def test_risk_distance_wrong_side_or_unknown_direction_is_nan():
    assert math.isnan(_alert(invalidation=2950.0).risk_distance())
    assert math.isnan(_alert(direction=0).risk_distance())
    assert math.isnan(_alert(direction=True).risk_distance())
    assert _alert().risk_distance() == pytest.approx(11.0)


def test_alert_text_nonmonotonic_targets_unknown_preserving_index():
    text = build_alert_text(_alert(targets=[2941.0, 2925.0, 2941.0]))
    assert "T1 2,941.0" in text
    assert "T2 unknown" in text and "T3 unknown" in text
    assert "2,925" not in text


def test_alert_text_score_fraction_not_rounded_into_golden():
    text = build_alert_text(_alert(score=59.6, is_golden=False))
    assert "score 59.6" in text and "GOLDEN" not in text
    assert "score 78" in build_alert_text(_alert())


def test_alert_text_empty_targets_and_backing_are_unknown():
    text = build_alert_text(_alert(targets=[], factors=[]))
    assert "Targets: unknown" in text
    assert "Backing: none recorded" in text


def test_alert_text_zero_risk_distance_not_atr_claim():
    text = build_alert_text(_alert(invalidation=2912.0))
    assert "0.00x ATR" not in text


def test_clean_multiline_separators_and_controls_do_not_join():
    out = clean_multiline_text("alpha\rbeta\u2028gamma\x00delta")
    assert "alphabeta" not in out and "gammadelta" not in out
    assert "\x00" not in out


# -------------------------------------------------------------- narrator
def test_narrator_duplicate_contradictory_facts_not_last_wins():
    out = narrate({"direction": 1, "score": 70, "targets": [],
                   "factors": [
                       ("liquidity sweep of buy-side pool @ 2,920.0, "
                        "1 bars ago"),
                       ("liquidity sweep of sell-side pool @ 2,900.0, "
                        "2 bars ago"),
                       "CHOCH confirms the sweep reversal"]})
    assert "Swept the sell-side" not in out
    assert "contradict" in out.lower()
    out = narrate({"direction": 1, "score": 70, "targets": [],
                   "factors": ["trend-aligned continuation (down)",
                               "trend-aligned continuation (up)"]})
    assert "trend's up" not in out
    assert "contradict" in out.lower()


def test_narrator_zero_displacement_and_room_not_claimed():
    out = narrate({"direction": 1, "score": 70, "targets": [2925.0],
                   "factors": ["displacement 0.0x ATR",
                               "room to next liquidity pool: 0.0x ATR"]})
    assert "0.0x ATR" not in out


def test_narrator_empty_context_unknown_not_signal_fired():
    for ctx in (None, {}, {"factors": [], "targets": []}):
        out = narrate(ctx)
        assert "Signal fired" not in out
        assert "unknown" in out.lower()
    out = narrate({"direction": 1, "factors": [], "score": 59.6})
    assert "59.6" in out and "score 60" not in out


# --------------------------------------------------------------- summary
def test_summary_junk_records_unknown_not_zero_counts():
    for records in (None, "junk", {"type": "close"}, 42):
        out = build_daily_summary(day=_DAY, records=records)
        assert "Trades closed: 0" not in out
        assert "Opened: 0" not in out
        assert "unknown" in out.lower()


def test_summary_generator_failure_is_unknown_not_partial_zero():
    def boom():
        yield {"type": "close", "ts": f"{_DAY}T12:00:00+00:00",
               "pnl_money": 10.0, "r_net": 1.0}
        raise RuntimeError("journal torn")
    out = build_daily_summary(day=_DAY, records=boom())
    assert "Trades closed: 1" not in out
    assert "unknown" in out.lower()


def test_summary_date_only_stamp_and_junk_halt_drawdown_unknown():
    out = build_daily_summary(day=_DAY, records=[
        {"type": "close", "ts": _DAY, "pnl_money": 10.0,
         "r_net": 1.0}])
    assert "Trades closed: 0" in out
    out = build_daily_summary(day=_DAY, records=[], halted="false",
                              drawdown_pct=2.0)
    assert "halt" in out.lower() and "unknown" in out.lower()
    assert "200.0%" not in out


# ---------------------------------------------------------------- bundle
def test_bundle_member_extra_keys_refused():
    member = {"name": "a.txt", "size": 1, "sha256": _SHA,
              "path": "../../etc/passwd"}
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([member], created_by="gs")


def test_file_member_symlink_refused_and_size_hash_one_read(tmp_path):
    real = tmp_path / "real.txt"
    real.write_bytes(b"hello")
    entry = file_member("real.txt", real)
    assert entry["size"] == 5
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    with pytest.raises((ValueError, TypeError)):
        file_member("link.txt", link)


# ------------------------------------------------------------ desk bundle
def test_desk_png_duplicate_ihdr_and_junk_idat_refused(tmp_path):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)
                              & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", 2, 3, 8, 2, 0, 0, 0)
    dup = _png(extra_chunks=[(b"IHDR", ihdr)])
    for png in (dup,
                _png(idat=b"not-zlib-at-all"),
                _png(ihdr_tail=(3, 2, 0, 0, 0)),
                _png(ihdr_tail=(8, 1, 0, 0, 0)),
                _png(ihdr_tail=(8, 2, 1, 0, 0))):
        with pytest.raises((ValueError, TypeError)):
            build_desk_bundle(out_dir=tmp_path, day=_DAY, png=png,
                              caption="Desk card")
    assert chunk  # helper shape sanity


def test_desk_caption_markup_neutralised_and_stats_consistent(tmp_path):
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=_DAY, png=_png(),
        caption="**TAKE** `filled` today",
        stats={"trades": 0, "pnl": 500.0, "win_rate": 100.0,
               "equity": -10.0, "halted": False})
    assert "**" not in family["caption"]
    assert "`" not in family["caption"]
    assert family["stats"]["pnl"] is None
    assert family["stats"]["win_rate"] is None
    assert family["stats"]["equity"] is None


# -------------------------------------------------------------- positions
def test_position_fill_wrong_side_stop_unknown_not_presented():
    pn = PositionNotifier()
    out = pn.on_fill(ticket=1, alert_id="A", direction=1,
                     fill_price=2912.0, volume=0.01, stop=2950.0)
    assert "FILLED" in out and "stop unknown" in out
    assert "2,950" not in out
    out = pn.on_fill(ticket=1, alert_id="A", direction=-1,
                     fill_price=2912.0, volume=0.01, stop=2900.0)
    assert "stop unknown" in out


def test_position_tiny_price_and_lots_not_fabricated_zero():
    out = PositionNotifier().on_fill(
        ticket=1, alert_id="A", direction=1, fill_price=1e-9,
        volume=1e-9, stop=2900.0)
    assert "entry 0." not in out and " 0. lots" not in out


def test_position_close_pnl_r_sign_contradiction_r_unknown():
    pn = PositionNotifier()
    out = pn.on_close(ticket=1, direction=1, exit_price=2920.0,
                      reason="tp", pnl_money=10.0, r_net=-1.0,
                      hold_bars=3)
    assert "R unknown" in out and "-1.00R" not in out
    out = pn.on_close(ticket=1, direction=1, exit_price=2920.0,
                      reason="tp", pnl_money=0.0, r_net=1.0,
                      hold_bars=3)
    assert "R unknown" in out


def test_position_sender_none_result_is_delivered_contract():
    class Sender:
        def send_text(self, text, silent=False):
            return None
    out = PositionNotifier(Sender()).on_breakeven(
        ticket=1, direction=1)
    assert "send failed" not in out


def test_legit_paths_still_render():
    assert "LONG" in build_alert_text(_alert())
    out = PositionNotifier().on_fill(
        ticket=7, alert_id="A", direction=1, fill_price=2912.0,
        volume=0.01, stop=2901.0)
    assert "FILLED" in out and "stop 2,901.0" in out
    assert SimpleNamespace  # import sanity for shim-shaped callers
