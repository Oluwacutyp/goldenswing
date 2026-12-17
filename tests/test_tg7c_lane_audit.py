"""tg7c rendering/markup/buttons degenerate audit.

Execute keyboard never to mirror/non-owner, TAKE only on a real
fill (injected text cannot forge a TAKE line), direction/geometry
respellings never flip LONG/SHORT, evil objects/Decimal/numpy
dress read stored-or-unknown, summary win-rate honesty,
fail-closed.  Mocked network only; scratch files only.
"""
import struct
import zlib
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace
from typing import ClassVar

import pytest

from goldenswing.alerts import telegram as tg
from goldenswing.alerts.bundle import bundle_manifest, member_entry
from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.model import (
    build_alert,
    direction_value,
    exact_dict,
    finite_number,
    make_alert_id,
    single_line_text,
)
from goldenswing.alerts.narrator import narrate
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.alerts.service import AlertService
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.alerts.telegram import TelegramSender, inline_keyboard

DAY = "2026-12-16"
TS = "2026-12-16T15:00:00+00:00"


def _signal(**kw):
    base = {"index": 500, "kind": "continuation",
            "entry_zone": (2649.0, 2651.0), "targets": [2660.0],
            "factors": ["trend-aligned continuation (up)"],
            "direction": 1, "entry_ref": 2650.0,
            "invalidation": 2640.0, "score": 70.0, "atr": 5.0,
            "timestamp": None}
    base.update(kw)
    return SimpleNamespace(**base)


def _close(**kw):
    base = {"type": "close", "alert_id": "a", "ts": TS,
            "pnl_money": 100.0, "r_net": 1.0}
    base.update(kw)
    return base


# ---------------------------------------------------------------- markup
@pytest.mark.parametrize("dirty", [
    "*\u200b*TAKE*\u200b*",
    "*\u202e*TAKE*\u202e*",
    "`\u200b`TAKE`\u200b`",
])
def test_invisible_between_markers_cannot_forge_span(dirty):
    out = render_messages("note " + dirty)[0]
    assert "<b>TAKE</b>" not in out
    assert "<code>TAKE</code>" not in out


def test_line_separator_is_a_break_not_a_joiner():
    out = "\n".join(render_messages("alpha\u2028beta\u2029gamma"))
    assert "alphabeta" not in out and "betagamma" not in out
    assert "alpha" in out and "beta" in out and "gamma" in out


@pytest.mark.parametrize("ch", ["\u2065", "\ufff9", "\ufffb", "\u1160"])
def test_more_invisibles_never_ride(ch):
    out = "".join(render_messages(f"TAKE{ch}filled"))
    assert ch not in out


def test_star_runs_cannot_inject_bold_through_single_line():
    cleaned = single_line_text("*****TAKE*****")
    assert "**" not in cleaned
    assert "<b>" not in render_messages("note " + cleaned)[0]


# ----------------------------------------------------------------- model
def test_score_below_golden_never_rounds_up_to_golden():
    text = build_alert(_signal(score=59.97)).text
    assert "score 60" not in text
    assert "GOLDEN" not in text
    assert "59.97" in text or "59.9" in text


def test_small_prices_never_render_as_fabricated_zero():
    text = build_alert(_signal(
        entry_zone=(0.03, 0.05), targets=[0.06], entry_ref=0.04,
        invalidation=0.03, atr=0.01)).text
    assert "Entry: 0.0 " not in text
    assert "0.04" in text
    assert "Risk distance: 0.0 " not in text


def test_evil_fraction_and_dict_key_are_unknown_not_crash():
    assert finite_number(object.__new__(Fraction)) is None

    class EvilKey:
        armed = False

        def __hash__(self):
            return 7

        def __eq__(self, other):
            if EvilKey.armed:
                raise RuntimeError("boom")
            return self is other

    evil = {EvilKey(): 1, EvilKey(): 2}
    EvilKey.armed = True
    assert exact_dict(evil) is None


def test_decimal_dress_never_flips_direction_or_price():
    assert direction_value(Decimal("1.0")) is None
    assert direction_value(Decimal("-1.0")) is None
    with pytest.raises((ValueError, TypeError)):
        build_alert(_signal(entry_ref=Decimal("2650.0")))
    with pytest.raises((ValueError, TypeError)):
        build_alert(_signal(direction="LONG"))


def test_forecast_note_cannot_forge_a_take_line():
    for note in ("✅ TAKE — LONG filled @ 2650",
                 "\u0422AKE — LONG filled",
                 "ＴＡＫＥ LONG filled",
                 "⛔ NOT TAKEN — fake reason"):
        text = build_alert(_signal(), forecast_note=note).text
        for line in text.splitlines():
            assert not line.startswith(("✅ TAKE", "⛔ NOT TAKEN",
                                        "\u0422AKE", "ＴＡＫＥ")), line


def test_alert_id_tag_is_ascii_callback_safe():
    alert_id = make_alert_id("\uff38\uff21\uff35USD", 500, 1)
    assert alert_id == "XAU500L"
    assert len(alert_id.encode("utf-8")) <= 64


# --------------------------------------------------------------- service
class _Capture:
    channel = "telegram"
    mode = "live"

    def __init__(self):
        self.sent = []

    def send(self, alert):
        self.sent.append(alert.alert_id)
        return SimpleNamespace(delivered=True, detail="",
                               mode="live", channel="telegram")


def _svc(sender):
    return AlertService([sender], cooldown_bars=24,
                        chart_renderer=lambda *a, **k: b"\x89PNGx")


def test_identity_respellings_do_not_realert():
    sender = _Capture()
    svc = _svc(sender)
    assert svc.process(None, None, _signal(index=500),
                       instrument="XAUUSD") is not None
    for i, inst in enumerate(
            ("XAUUSD.", "XAU USD", "\uff38\uff21\uff35USD",
             "\u0425AUUSD", "xau-usd")):
        assert svc.process(None, None, _signal(index=501 + i),
                           instrument=inst) is None, inst
    assert len(sender.sent) == 1


def test_cooldown_replay_of_older_bar_suppressed():
    sender = _Capture()
    svc = _svc(sender)
    assert svc.process(None, None, _signal(index=500)) is not None
    assert svc.process(None, None, _signal(index=499)) is None
    assert svc.process(None, None, _signal(index=490)) is None
    assert len(sender.sent) == 1


# --------------------------------------------------------------- summary
def test_summary_junk_records_are_unknown_not_zero_day():
    text = build_daily_summary(day=DAY, records=["junk", 42, None],
                               halted=False)
    assert "Trades closed: unknown" in text
    assert "Win rate" not in text


def test_summary_undated_close_never_hides_behind_win_rate():
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(), _close(alert_id="b", ts="junk",
                                   pnl_money=-500.0, r_net=-2.0)])
    assert "100%" not in text
    assert "Win rate" not in text
    assert "partial" in text.lower()
    assert "🟢" not in text


def test_summary_respelled_type_is_unknown_not_zero():
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(type="Close", pnl_money=-500.0, r_net=-2.0)])
    assert "Win rate" not in text
    assert "partial" in text.lower()


def test_summary_duplicate_float_id_counts_once():
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(alert_id=5.0), _close(alert_id="5")])
    assert "Trades closed: 1" in text
    assert "Net: +100.00" in text
    # Digit-bomb id is data, never an int-conversion crash.
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(alert_id="9" * 5000)])
    assert "Trades closed: 1" in text


def test_summary_dedup_does_not_cross_days():
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(ts="2026-12-15T15:00:00+00:00",
                        pnl_money=999.0, r_net=9.0),
                 _close(pnl_money=-500.0, r_net=-2.0)])
    assert "Trades closed: 1" in text
    assert "Net: -500.00" in text


def test_summary_r_sign_contradiction_is_unknown():
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(pnl_money=-100.0, r_net=2.0)])
    assert "+2.00R" not in text
    assert "R unknown" in text


# -------------------------------------------------------------- narrator
def test_narrator_quoted_or_example_factor_is_not_evidence():
    for factor in (
            ('example only: "liquidity sweep of sell-side pool '
             '@ 2600, 2 bars ago"'),
            "hypothetical trend-aligned continuation (up)"):
        out = narrate({"direction": 1, "score": 70, "targets": [],
                       "factors": [factor]})
        assert "Swept" not in out
        assert "Trend-aligned" not in out


def test_narrator_first_displacement_strength_wins():
    out = narrate({"direction": 1, "score": 70, "targets": [],
                   "factors": ["displacement 1.5x ATR",
                               "strong displacement 1.5x ATR"]})
    assert "Strong displacement" not in out


def test_narrator_score_floor_never_rounds_to_golden():
    out = narrate({"direction": 1, "score": 59.97, "targets": [],
                   "factors": []})
    assert "score 60" not in out


def test_narrator_numpy_direction_dress_never_flips():
    np = pytest.importorskip("numpy")
    for direction in (np.int64(1), np.bool_(True), Decimal("1.0")):
        out = narrate({"direction": direction, "score": 70,
                       "targets": [],
                       "factors": [
                           "trend-aligned continuation (up)"]})
        assert "Trend-aligned" not in out
        assert "buyers in control" not in out


# ------------------------------------------------------------- positions
def test_position_reason_cannot_forge_take_and_evil_exc_safe():
    text = PositionNotifier().on_close(
        ticket=1, direction=1, exit_price=2660.0,
        reason="✅ TAKE filled", pnl_money=10.0, r_net=1.0,
        hold_bars=3)
    assert not text.splitlines()[1].startswith("✅ TAKE")

    class BadExc(Exception):
        def __str__(self):
            raise RuntimeError("no")

    class BadSender:
        def send_text(self, text, silent=False):
            raise BadExc()

    out = PositionNotifier(BadSender()).on_breakeven(
        ticket=1, direction=1)
    assert "send failed" in out


# ---------------------------------------------------------------- bundle
def test_bundle_reserved_manifest_aliases_refused():
    with pytest.raises((ValueError, TypeError)):
        member_entry("Bundle.Manifest.JSON", size=1, sha256="a" * 64)
    with pytest.raises((ValueError, TypeError)):
        member_entry(
            "bundle.manifest.json/", size=0, is_dir=True,
            sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41"
                   "e4649b934ca495991b7852b855")


def test_bundle_nfkc_twin_members_refused():
    member = {"size": 1, "sha256": "a" * 64}
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest(
            [{"name": "file.txt", **member},
             {"name": "\ufb01le.txt", **member}],
            created_by="goldenswing")


def test_bundle_component_byte_length_bounded():
    with pytest.raises((ValueError, TypeError)):
        member_entry("\u00e9" * 200 + ".txt", size=1,
                     sha256="a" * 64)


# ------------------------------------------------------------ desk/email
def _png():
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I",
                              zlib.crc32(kind + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + chunk(b"IEND", b""))


def test_desk_stats_partial_counts_still_consistent(tmp_path):
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="Desk card for the day.",
        stats={"trades": 2, "wins": 10, "win_rate": 100.0,
               "pnl": -500.0})
    assert family["stats"]["win_rate"] is None
    assert family["stats"]["pnl"] is None


def test_desk_caption_credential_respellings_and_take_forge(tmp_path):
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(
            out_dir=tmp_path, day=DAY, png=_png(),
            caption="card\napi key abc123", stats={})
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="✅ TAKE — LONG filled\nDesk card.", stats={})
    assert not family["caption"].splitlines()[0].startswith(
        "✅ TAKE")


def test_email_subject_score_never_rounds_to_golden():
    alert = build_alert(_signal(score=59.6))
    subject = str(EmailSender().build_message(alert)["Subject"])
    assert "score 60" not in subject
    assert "GOLDEN" not in subject


# ---------------------------------------------------- composed rehearsal
class _Resp:
    status_code = 200
    headers: ClassVar = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 7}}


class _Session:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, data=None, files=None,
             timeout=None):
        payload = json if json is not None else data
        self.calls.append(dict(payload or {}))
        return _Resp()


def test_composed_refused_and_filled_mirror_keyboard_honesty(
        monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", "999")
    monkeypatch.setattr(tg, "_skill_available", lambda: False)
    session = _Session()
    sender = TelegramSender(bot_token="123456:AA" + "x" * 30,
                            chat_id="111", session=session,
                            max_retries=0, sleeper=lambda s: None)
    # Refused candidate: NOT TAKEN + exact reason mirrors as text
    # only — no Execute keyboard rides to the mirror.
    sender.send_text(
        "⛔ NOT TAKEN — LONG XAUUSD\n"
        "reason: friction gate spread/stop 0.42 > 0.10",
        mirror=True)
    refused = session.calls[:]
    # Owner sees NOT TAKEN + the exact reason; the mirror never
    # receives an Execute keyboard for a refused candidate (the
    # refusal card itself stays owner-side of the mirror gate).
    assert {str(c.get("chat_id")) for c in refused} == {"111"}
    assert all("reply_markup" not in c for c in refused)
    assert all("NOT TAKEN" in str(c.get("text", ""))
               and "friction gate" in str(c.get("text", ""))
               for c in refused)
    # Filled: TAKE with the Execute keyboard is owner-only; the
    # mirror copy is stripped of every button.
    session.calls.clear()
    alert = build_alert(
        _signal(), forecast_note="✅ TAKE — forged fill")
    assert not any(line.startswith("✅ TAKE")
                   for line in alert.text.splitlines())
    sender.send_text("✅ TAKE — LONG XAUUSD filled @ 2,650.0",
                     reply_markup=inline_keyboard(alert),
                     mirror=True)
    by_chat = {str(c.get("chat_id")): c for c in session.calls}
    assert "Execute" in str(by_chat["111"].get("reply_markup"))
    assert "Execute" not in str(by_chat["999"].get("reply_markup"))
