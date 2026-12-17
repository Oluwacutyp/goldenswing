"""tg3 slice B audit: alerts markup/outbox/service/email/summary/
positions/model/bundle/desk_bundle hardening."""
import base64
import json
import math
import os
import time
import zipfile
from types import SimpleNamespace

import pytest

from goldenswing.alerts.bundle import (
    BUNDLE_MANIFEST_NAME,
    bundle_manifest,
    bundle_manifest_bytes,
    bytes_member,
    member_entry,
)
from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.markup import caption_parts, render_html, render_messages
from goldenswing.alerts.model import (
    Alert,
    SendResult,
    build_alert,
    build_alert_text,
    make_alert_id,
    send_failure_detail,
)
from goldenswing.alerts.outbox import resolve_outbox, write_alert
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.alerts.service import AlertService
from goldenswing.alerts.summary import build_daily_summary

_REAL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC")


def _alert(**kw):
    base = {
        "alert_id": "XAU500L", "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "sweep_reversal", "score": 78.0,
        "is_golden": True, "entry_ref": 2912.0, "entry_zone": (2909.0, 2913.0),
        "invalidation": 2901.0, "targets": [2925.0], "factors": ["CHoCH confirms"],
        "timestamp": "2026-12-14 12:00", "bar_index": 500, "atr": 10.0,
        "forecast_note": None, "chart_png": b"\x89PNG-fake", "text": "LONG thesis"}
    base.update(kw)
    return Alert(**base)


def _signal(**kw):
    base = {
        "index": 500, "timestamp": "2026-12-14 12:00", "direction": 1,
        "score": 78.0, "kind": "sweep_reversal", "is_golden": True,
        "entry_ref": 2912.0, "entry_zone": (2909.0, 2913.0),
        "invalidation": 2901.0, "targets": [2925.0],
        "factors": ["CHoCH confirms"], "atr": 10.0}
    base.update(kw)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------- markup
@pytest.mark.parametrize("text", [
    "`a` " * 900, "**a** " * 700, "`x` **y** " * 500,
    "`" + "a" * 9000 + "`", "**" + "b" * 9000 + "**",
    "&<>" * 3000, "word " * 3000,
])
def test_markup_dense_parts_within_limit_balanced(text):
    parts = render_messages(text)
    assert parts and all(len(p) <= 4096 for p in parts)
    for p in parts:
        assert p.count("<code>") == p.count("</code>")
        assert p.count("<b>") == p.count("</b>")


def test_markup_render_html_refuses_over_limit():
    with pytest.raises(ValueError):
        render_html("`a` " * 900)
    assert len(render_html("short `code`")) <= 4096


def test_markup_whitespace_only_preserved_and_caption_honest_empty():
    assert render_messages("   \n\n  ") == ["   \n\n  "]
    parts = render_messages(" " * 9000)
    assert all(len(p) <= 4096 for p in parts)
    assert "".join(parts) == " " * 9000
    assert caption_parts("   \n ") == ("", None)


def test_markup_single_line_wrap_is_not_quadratic():
    text = "word " * 60000
    start = time.monotonic()
    parts = render_messages(text)
    elapsed = time.monotonic() - start
    assert all(len(p) <= 4096 for p in parts)
    assert elapsed < 2.0, elapsed


# ---------------------------------------------------------------- outbox
def test_outbox_sanitizes_id_and_channel_confined(tmp_path):
    a = _alert(alert_id="../../evil id\nx")
    paths = write_alert(tmp_path, a, "../telegram/../x")
    assert paths
    for p in paths:
        assert p.parent == tmp_path
        assert "/" not in p.name and ".." not in p.name.split(".")[0]
        assert all(c.isalnum() or c in "._-" for c in p.name)
    assert not (tmp_path.parent / "evil").exists()


def test_outbox_symlink_target_not_followed(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    (tmp_path / "XAU500L.telegram.txt").symlink_to(victim)
    with pytest.raises((ValueError, FileExistsError, OSError)):
        write_alert(tmp_path, _alert(), "telegram")
    assert victim.read_text() == "keep me"
    # no partial png/meta either
    assert not (tmp_path / "XAU500L.telegram.png").exists()
    assert not (tmp_path / "XAU500L.json").exists()


def test_outbox_duplicate_consistent_or_refused(tmp_path):
    write_alert(tmp_path, _alert(), "telegram")
    # same alert again: idempotent, consistent
    write_alert(tmp_path, _alert(), "telegram")
    meta = json.loads((tmp_path / "XAU500L.json").read_text())
    assert meta["score"] == 78.0
    # different alert, same id: refused, old files untouched
    with pytest.raises((ValueError, FileExistsError)):
        write_alert(tmp_path, _alert(score=10.0, text="other"), "telegram")
    assert "LONG thesis" in (tmp_path / "XAU500L.telegram.txt").read_text()
    assert json.loads((tmp_path / "XAU500L.json").read_text())["score"] == 78.0
    # different channel, same id, different alert: meta mismatch refused
    with pytest.raises((ValueError, FileExistsError)):
        write_alert(tmp_path, _alert(score=10.0, text="other"), "email")
    assert not (tmp_path / "XAU500L.email.txt").exists()


def test_outbox_corrupt_meta_replaced_honestly(tmp_path):
    write_alert(tmp_path, _alert(), "telegram")
    (tmp_path / "XAU500L.json").write_text("{corrupt NaN")
    write_alert(tmp_path, _alert(), "telegram")
    meta = json.loads((tmp_path / "XAU500L.json").read_text(),
                      parse_constant=lambda c: (_ for _ in ()).throw(
                          ValueError(c)))
    assert meta["alert_id"] == "XAU500L" and meta["score"] == 78.0


def test_outbox_nonfinite_meta_strict_json_null(tmp_path):
    a = _alert(score=float("nan"), entry_ref=float("inf"),
               invalidation=float("-inf"), is_golden=1, direction=True,
               entry_zone=(float("nan"), 2913.0),
               targets=[float("inf")])
    write_alert(tmp_path, a, "telegram")
    raw = (tmp_path / "XAU500L.json").read_text()
    assert "NaN" not in raw and "Infinity" not in raw
    meta = json.loads(raw, parse_constant=lambda c: (_ for _ in ()).throw(
        ValueError(c)))
    assert meta["score"] is None and meta["entry_ref"] is None
    assert meta["invalidation"] is None
    assert meta["is_golden"] is False and meta["direction"] is None
    assert meta["entry_zone"] == [None, 2913.0]
    assert meta["targets"] == [None]


@pytest.mark.parametrize("kw", [
    {"factors": "abc"}, {"factors": [object()]}, {"factors": [{"x": 1}]},
    {"entry_zone": "ab"}, {"entry_zone": (1.0,)},
    {"entry_zone": (1.0, "x")}, {"chart_png": "png"},
    {"chart_png": 5}, {"targets": "123"}, {"targets": ["2925"]},
])
def test_outbox_junk_no_partial_writes(tmp_path, kw):
    with pytest.raises((ValueError, TypeError)):
        write_alert(tmp_path, _alert(**kw), "telegram")
    assert list(tmp_path.iterdir()) == []


def test_resolve_outbox_junk_falls_back(monkeypatch, tmp_path):
    monkeypatch.delenv("GS_ALERT_OUTBOX", raising=False)
    for junk in (123, ["x"], object(), b"/tmp/x", "  ", "\x00bad"):
        assert resolve_outbox(junk).name == "alert_outbox"
    monkeypatch.setenv("GS_ALERT_OUTBOX", str(tmp_path / "envbox"))
    assert resolve_outbox(123) == tmp_path / "envbox"
    assert resolve_outbox(tmp_path / "explicit") == tmp_path / "explicit"


# ---------------------------------------------------------------- service
class _Sender:
    def __init__(self, name="stub", fail=False, delivered=True):
        self.name = name
        self.fail = fail
        self.delivered = delivered
        self.sent = []

    def send(self, alert):
        self.sent.append(alert.alert_id)
        if self.fail:
            raise RuntimeError("boom\ninjected")
        return SendResult(self.name, self.delivered, "live", "ok")


def _svc(senders, **kw):
    kw.setdefault("chart_renderer", lambda *a, **k: b"png")
    return AlertService(senders, **kw)


def test_service_sender_failure_isolated_and_dedup_recorded():
    good, bad, good2 = _Sender("a"), _Sender("b", fail=True), _Sender("c")
    svc = _svc([good, bad, good2], cooldown_bars=24)
    alert = svc.process(None, None, _signal(index=500))
    assert alert is not None
    assert good.sent and good2.sent          # isolation both sides
    assert [r.delivered for r in alert.send_results] == [True, False, True]
    assert "boom" in alert.send_results[1].detail
    assert "\n" not in alert.send_results[1].detail
    # retry does not duplicate the delivered senders
    assert svc.process(None, None, _signal(index=500)) is None
    assert len(good.sent) == 1 and len(good2.sent) == 1


@pytest.mark.parametrize("bad", [0, -1, True, 24.0, "24", float("nan"), None])
def test_service_cooldown_strict_positive_int(bad):
    with pytest.raises((ValueError, TypeError)):
        _svc([], cooldown_bars=bad)


def test_service_dedup_full_instrument_identity():
    sender = _Sender()
    svc = _svc([sender], cooldown_bars=24)
    assert svc.process(None, None, _signal(index=500),
                       instrument="XAUUSD") is not None
    # same 3-char prefix, same bar/direction, different instrument
    assert svc.process(None, None, _signal(index=500),
                       instrument="XAUJPY") is not None
    assert len(sender.sent) == 2
    # exact repeat still suppressed
    assert svc.process(None, None, _signal(index=500),
                       instrument="XAUUSD") is None


def test_make_alert_id_bounded_and_normal_shape_kept():
    assert make_alert_id("XAUUSD", 500, 1) == "XAU500L"
    for idx in (10 ** 100, -(10 ** 50), True, "500", 500.9, None):
        aid = make_alert_id("XAUUSD", idx, 1)
        assert len(aid.encode()) <= 64
        assert all(c.isalnum() for c in aid)
    assert make_alert_id("XAUUSD", 500, True).endswith("X")
    assert make_alert_id("XAUUSD", 500, 0).endswith("X")


@pytest.mark.parametrize("senders", [None, "telegram", [object()], [123]])
def test_service_senders_validated(senders):
    with pytest.raises((ValueError, TypeError)):
        _svc(senders)


def test_service_renderer_validated_and_return_checked():
    with pytest.raises((ValueError, TypeError)):
        AlertService([], chart_renderer="not-callable")
    sender = _Sender()
    svc = AlertService([sender],
                       chart_renderer=lambda *a, **k: "not-bytes")
    with pytest.raises((ValueError, TypeError)):
        svc.process(None, None, _signal(index=500))
    assert sender.sent == []


def test_service_out_of_order_bar_no_rewind():
    sender = _Sender()
    svc = _svc([sender], cooldown_bars=24)
    assert svc.process(None, None, _signal(index=500)) is not None
    svc.process(None, None, _signal(index=470))   # out of order
    # cooldown still measured from 500, not rewound to 470
    assert svc.process(None, None, _signal(index=510)) is None


def test_service_sender_junk_result_normalized():
    class Junk:
        def send(self, alert):
            return SimpleNamespace(delivered="yes", detail=123)
    svc = _svc([Junk()])
    alert = svc.process(None, None, _signal(index=500))
    assert alert.send_results[0].delivered is False
    assert isinstance(alert.send_results[0].detail, str)


# ---------------------------------------------------------------- email
def test_email_unknown_direction_score_and_golden_strict():
    s = EmailSender(host="smtp.example.com", recipient="a@b.c",
                    user="u@x.y")
    msg = s.build_message(_alert(direction=0, score=float("nan"),
                                 is_golden=1))
    subj = str(msg["Subject"])
    assert "UNKNOWN" in subj and "SHORT" not in subj
    assert "unknown" in subj and "nan" not in subj.lower()
    assert "GOLDEN" not in subj
    msg2 = s.build_message(_alert(direction=True, score="78",
                                  is_golden="yes"))
    assert "UNKNOWN" in str(msg2["Subject"])
    assert "GOLDEN" not in str(msg2["Subject"])


def test_email_attachment_filename_sanitized_and_header_junk():
    s = EmailSender(host="smtp.example.com", recipient="a@b.c",
                    user="u@x.y")
    msg = s.build_message(_alert(
        alert_id="../../evil\r\nBcc: x@y.z",
        instrument="XAUUSD\r\nBcc: x@y.z", mode="swing\nHACK"))
    subj = str(msg["Subject"])
    assert "\n" not in subj and "\r" not in subj
    assert msg["Bcc"] is None
    atts = list(msg.iter_attachments())
    assert len(atts) == 1
    fname = atts[0].get_filename()
    assert "/" not in fname and "\n" not in fname and ".." not in fname
    # header junk in config: unconfigured/outbox, never a crash
    bad = EmailSender(host="h\r\nX: y", recipient="a@b.c\r\nBcc: x@y.z",
                      user="u@x.y")
    assert bad.mode == "outbox"
    res = bad.send(_alert())
    assert res.delivered is False


# ---------------------------------------------------------------- summary
_DAY = "2026-12-14"


def _rec(**kw):
    base = {"type": "close", "ts": f"{_DAY}T12:00:00+00:00",
            "pnl_money": 10.0, "r_net": 1.0}
    base.update(kw)
    return base


def test_summary_r_unknown_not_partial_total():
    out = build_daily_summary(day=_DAY, records=[
        _rec(), _rec(r_net=None), _rec(r_net=float("nan"))])
    assert "R unknown" in out
    assert "+1.00R" not in out and "3.00R" not in out


def test_summary_overflow_finite_or_unknown():
    out = build_daily_summary(day=_DAY, records=[
        _rec(pnl_money=1e308, r_net=1e308),
        _rec(pnl_money=1e308, r_net=1e308)])
    assert "inf" not in out.lower()
    assert "unknown" in out.lower()


def test_summary_generator_records_consumed():
    out = build_daily_summary(day=_DAY, records=(r for r in [_rec()]))
    assert "Trades closed: 1" in out


def test_summary_str_bool_numerics_refused():
    out = build_daily_summary(
        day=_DAY, records=[_rec(pnl_money="10", r_net=True)],
        balance="1000", drawdown_pct="0.1")
    # Present-but-corrupt renders unknown, never silently
    # omitted beside a healthy recap (risk6c, battery43 pin
    # trued) — and the corrupt values never leak as numbers.
    assert "Balance: unknown" in out
    assert "Drawdown today: unknown" in out
    assert "1000" not in out and "1,000" not in out
    assert "10.0%" not in out
    assert "PnL unknown" in out


def test_summary_drawdown_sane_range_and_counts_exact():
    for dd in (-0.5, 1.5, 15.0, float("inf"), True):
        out = build_daily_summary(day=_DAY, records=[],
                                  drawdown_pct=dd)
        # Out-of-range/bool drawdown says unknown (risk6c);
        # its value is never rendered as a percentage.
        assert "Drawdown today: unknown" in out, dd
        for leak in ("-50.0%", "150.0%", "1,500.0%", "100.0%",
                     "inf%"):
            assert leak not in out, (dd, leak)
    out = build_daily_summary(day=_DAY, records=[], drawdown_pct=0.1)
    assert "Drawdown today: 10.0%" in out
    out = build_daily_summary(day=_DAY, records=[],
                              open_positions="2\nHACK", alerts_sent=2.5)
    assert "HACK" not in out and "2.5" not in out
    out = build_daily_summary(day=_DAY, records=[], open_positions=True,
                              alerts_sent="3")
    assert "Open positions: True" not in out
    assert "alerts sent: 3" not in out


def test_summary_text_fields_single_line():
    out = build_daily_summary(day=_DAY, records=[], halted=True,
                              halt_reason="stop\r\nFAKE LINE")
    assert "FAKE LINE" in out
    assert "\nFAKE LINE" not in out
    assert all("\r" not in line for line in out.split("\n"))


# ---------------------------------------------------------------- positions
class _PosSender:
    def __init__(self, res):
        self.res = res

    def send_text(self, text, silent=False):
        return self.res


@pytest.mark.parametrize("delivered", [1, "yes", None])
def test_positions_delivered_is_true_only(delivered):
    n = PositionNotifier(_PosSender(
        SimpleNamespace(delivered=delivered, detail="nope")))
    out = n.on_breakeven(ticket=1, direction=1)
    assert "send failed" in out


def test_positions_bool_str_numerics_and_negative_volume():
    n = PositionNotifier(None)
    out = n.on_fill(ticket=1, alert_id="A", direction=1,
                    fill_price="2912", volume=-0.5, stop=True)
    assert "unknown" in out and "-0.50" not in out and "2,912" not in out
    out = n.on_close(ticket=1, direction=1, exit_price=2900.0,
                     reason="stop", pnl_money="10", r_net=True,
                     hold_bars=3)
    assert "PnL unknown" in out and "R unknown" in out


def test_positions_text_injection_single_line():
    n = PositionNotifier(None)
    out = n.on_fill(ticket="1\nFAKE", alert_id="A\nFAKE", direction=1,
                    fill_price=1.0, volume=0.1, stop=1.0,
                    instrument="XAUUSD\nFAKE")
    assert "\nFAKE" not in out
    out = n.on_close(ticket=1, direction=1, exit_price=1.0,
                     reason="stop\nFAKE", pnl_money=1.0, r_net=1.0,
                     hold_bars="3\nFAKE")
    assert "\nFAKE" not in out


# ---------------------------------------------------------------- model
def test_model_bool_and_huge_numerics_unknown():
    a = _alert(score=True, entry_ref=10 ** 400, invalidation=False,
               targets=[True, "2925"], atr="10", is_golden=1)
    text = build_alert_text(a)          # must not crash
    assert "score unknown" in text
    assert "GOLDEN" not in text
    assert "Entry: unknown" in text
    assert math.isnan(a.risk_distance())


def test_model_forecast_junk_and_text_injection():
    a = _alert(instrument="XAUUSD\nFAKE", mode="swing\nFAKE",
               kind="sweep\nFAKE", forecast_note=123,
               factors=["real factor\nFAKE", 123, None, object()])
    text = build_alert_text(a)
    assert "\nFAKE" not in text
    assert "object at 0x" not in text
    a2 = _alert(forecast_note="note\r\nFAKE")
    assert "\nFAKE" not in build_alert_text(a2)


@pytest.mark.parametrize("kw", [
    {"entry_zone": "ab"}, {"entry_zone": (1.0,)},
    {"entry_zone": (1.0, float("nan"))}, {"factors": "abc"},
    {"factors": ["ok", 5]}, {"targets": "123"},
    {"targets": [True]}, {"targets": [float("inf")]},
])
def test_build_alert_structural_junk_refused(kw):
    with pytest.raises((ValueError, TypeError)):
        build_alert(_signal(**kw))


def test_build_alert_forecast_junk_no_crash():
    a = build_alert(_signal(), forecast_note=object())
    assert a.forecast_note is None
    assert "object at 0x" not in a.text


def test_send_failure_detail_strict():
    assert send_failure_detail(
        SimpleNamespace(delivered=True, detail="x")) is None
    for delivered in (1, "yes", None, 0, False):
        out = send_failure_detail(
            SimpleNamespace(delivered=delivered, detail=123))
        assert out == "send failed"
    out = send_failure_detail(
        SimpleNamespace(delivered=False, detail="bad\r\nFAKE"))
    assert isinstance(out, str) and "\n" not in out


# ---------------------------------------------------------------- bundle
_SHA = "a" * 64


@pytest.mark.parametrize("name", [
    "../evil.txt", "/abs.txt", "a/../../b", "a//b", "a/./b", "",
    "a\\b.txt", BUNDLE_MANIFEST_NAME, "x\nFAKE", None, 123,
])
def test_bundle_member_name_traversal_reserved_refused(name):
    with pytest.raises((ValueError, TypeError)):
        member_entry(name, size=1, sha256=_SHA)


@pytest.mark.parametrize("kw", [
    {"size": -1}, {"size": 1.5}, {"size": True}, {"size": "3"},
    {"is_dir": 1}, {"is_dir": "yes"}, {"sha256": ""},
    {"sha256": "xyz"}, {"sha256": 123},
])
def test_bundle_member_fields_exact(kw):
    base = {"size": 3, "sha256": _SHA}
    base.update(kw)
    with pytest.raises((ValueError, TypeError)):
        member_entry("a.txt", **base)


def test_bundle_manifest_duplicate_and_junk_shapes():
    m = {"name": "a.txt", "size": 1, "sha256": _SHA}
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([m, dict(m)], created_by="gs")
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([{"name": BUNDLE_MANIFEST_NAME, "size": 1,
                          "sha256": _SHA}], created_by="gs")
    for junk in (None, "members", {"name": "a"}, [123], [{"name": "a"}]):
        with pytest.raises((ValueError, TypeError)):
            bundle_manifest(junk, created_by="gs")
    # generator members consumed
    out = bundle_manifest((x for x in [m]), created_by="gs")
    assert out["members"][0]["name"] == "a.txt"


@pytest.mark.parametrize("created", [float("nan"), float("inf"), True,
                                     "now", 10 ** 400])
def test_bundle_created_at_finite(created):
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([], created_by="gs", created_at=created)
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest_bytes([], created_by=123)


def test_bytes_member_junk_data_refused():
    for junk in ("text", 5, None):
        with pytest.raises((ValueError, TypeError)):
            bytes_member("a.txt", junk)


# ---------------------------------------------------------------- desk bundle
def test_desk_bundle_symlink_not_followed(tmp_path):
    victim = tmp_path / "victim.zip"
    victim.write_bytes(b"keep")
    link = tmp_path / "goldenswing-desk-2026-12-14.zip"
    link.symlink_to(victim)
    with pytest.raises((ValueError, FileExistsError, OSError)):
        build_desk_bundle(out_dir=tmp_path, day="2026-12-14",
                          png=_REAL_PNG, caption="cap")
    assert victim.read_bytes() == b"keep"
    assert link.is_symlink()


def test_desk_bundle_surrogate_caption_and_currency_sanitized(tmp_path):
    path, family = build_desk_bundle(
        out_dir=tmp_path, day="2026-12-14", png=_REAL_PNG,
        caption="cap \ud800 text",
        stats={"currency": "USD\r\nFAKE\ud800", "pnl": 1.0})
    assert "\ud800" not in family["caption"]
    assert "\n" not in family["stats"]["currency"]
    assert "\ud800" not in family["stats"]["currency"]
    with zipfile.ZipFile(path) as zf:
        caption = zf.read("caption.txt").decode("utf-8")
        manifest = json.loads(zf.read("manifest.json"))
    assert "\ud800" not in caption
    assert manifest["caption"] == family["caption"]


def test_desk_bundle_atomic_replace_keeps_old_on_failure(tmp_path,
                                                         monkeypatch):
    path, _ = build_desk_bundle(out_dir=tmp_path, day="2026-12-14",
                                png=_REAL_PNG, caption="one")
    before = path.read_bytes()

    def boom(*a, **k):
        raise RuntimeError("zip boom")
    monkeypatch.setattr(zipfile.ZipFile, "writestr", boom)
    with pytest.raises(RuntimeError):
        build_desk_bundle(out_dir=tmp_path, day="2026-12-14",
                          png=_REAL_PNG, caption="two")
    assert path.read_bytes() == before
    leftovers = [p.name for p in tmp_path.iterdir()
                 if p.name != path.name]
    assert leftovers == []
    # and a clean rebuild replaces atomically
    monkeypatch.undo()
    path2, family = build_desk_bundle(out_dir=tmp_path,
                                      day="2026-12-14",
                                      png=_REAL_PNG, caption="two")
    assert path2 == path and family["caption"] == "two"
    assert os.path.getsize(path) == family["zip_bytes"]
