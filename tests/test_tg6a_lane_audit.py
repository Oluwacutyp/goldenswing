"""tg6a mirror/content-gating degenerate audit (round 6 slice A).

Next layer after rounds 1-5: lying subclasses whose CLAIMED value
(methods/iteration/get) differs from the STORED value later stages
read, respelled/duplicate keys, TOCTOU flipping properties between
classification and rendering/dispatch legs, aliasing/mutation
between legs, degenerate containers.  Mirror recipient is
receive-only signals/lifecycle; owner-only content never mirrors
even degenerate.  Fake transport only; scratch dirs only.
"""
import json
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from goldenswing.alerts import telegram as telegram_mod
from goldenswing.alerts.bundle import (
    bundle_manifest,
    file_member,
    member_entry,
    sha256_file,
)
from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.alerts.email import EmailSender, _valid_address, _valid_host
from goldenswing.alerts.model import (
    Alert,
    SendResult,
    build_alert,
    build_alert_text,
    clean_multiline_text,
    exact_int,
    finite_number,
    safe_filename_component,
    score_number,
    single_line_text,
)
from goldenswing.alerts.narrator import narrate
from goldenswing.alerts.outbox import write_alert
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.alerts.service import AlertService
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.alerts.telegram import (
    TelegramSender,
    _mirror_blocked_caption,
    _mirror_blocked_filename,
)

OWNER = "111"
RECIPIENT = "999"
TOKEN = "123456:fake-token-for-tests"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", RECIPIENT)
    monkeypatch.setattr(telegram_mod, "_skill_available", lambda: False)


class _Resp:
    def __init__(self):
        self.status_code = 200
        self.headers = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 7}}


class _Session:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, data=None, files=None, timeout=None):
        self.calls.append(SimpleNamespace(
            url=url, payload=dict(json or data or {}), files=files))
        return _Resp()

    @property
    def chats(self):
        return [str(c.payload.get("chat_id")) for c in self.calls]


def _sender(session=None):
    return TelegramSender(bot_token=TOKEN, chat_id=OWNER,
                          session=session or _Session(),
                          max_retries=0, sleeper=lambda s: None)


def _alert(**kw):
    base = {
        "alert_id": "XAU500L", "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "sweep_reversal", "score": 78.0,
        "is_golden": True, "entry_ref": 2912.0,
        "entry_zone": (2909.0, 2913.0), "invalidation": 2901.0,
        "targets": [2925.0], "factors": ["CHoCH confirms"],
        "timestamp": "2026-12-14 12:00", "bar_index": 500, "atr": 10.0,
        "forecast_note": None, "chart_png": b"\x89PNG-fake",
        "text": "🟢 ▲ LONG XAUUSD — score 78"}
    base.update(kw)
    return Alert(**base)


def _signal(**kw):
    base = {"index": 500, "kind": "sweep_reversal",
            "entry_zone": (2909.0, 2913.0), "targets": [2925.0],
            "factors": ["CHoCH confirms"], "direction": 1,
            "entry_ref": 2912.0, "invalidation": 2901.0,
            "score": 78.0, "atr": 10.0, "timestamp": "2026-12-14"}
    base.update(kw)
    return SimpleNamespace(**base)


# ------------------------------------------------- caption respellings
@pytest.mark.parametrize("caption", [
    "STАTUS: equity 1000",            # uppercase Cyrillic А
    "SТATUS: equity 1000",            # Cyrillic Т, unmapped before
    "Śtatus: equity 1000",      # combining acute
    "statús: equity 1000",
    "ꜱᴛᴀᴛᴜꜱ: equity 1000",        # small caps
    "5tatus: equity 1000",            # leet
    "st4tus: equity 1000",
    "Daily rec4p — closed trades",
    "GoldenSwing desk card daily recap",   # qualifier stacking >4
    "GoldenSwing\nDaily recap — closed trades",  # neutral line 1
    "Chart panel\nStatus: halted, equity 1000",
    "MT5 FILL pb ticket 1\nStatus: equity 1000",  # signal + owner line
    "DailyRecap — closed trades",     # glued compound
    "StatusReport: equity 1000",
    "recap2026 — closed trades",
    "Positions: 2 open",
    "Balance: 1000",
    "Equity curve — today",
    "Drawdown report",
    "Halt state: active",
    "GoldenSwing\n\n\nWeekly summary — closed trades",
])
def test_respelled_owner_caption_blocked(caption):
    assert _mirror_blocked_caption(caption) is True, caption


@pytest.mark.parametrize("caption", [
    "H1 — context",
    "Signal view — open in a browser, switch timeframes",
    "MT5 FILL pb — status filled, no error",
    "🟢 ▲ LONG XAUUSD — score 78\nTargets: unknown (none recorded)",
    "Reader chart — trendlines + levels + volume + RSI",
])
def test_signal_caption_still_not_blocked(caption):
    assert _mirror_blocked_caption(caption) is False, caption


@pytest.mark.parametrize("name", [
    "dailyrecap.pdf", "DailyRecap.pdf", "statusreport.png",
    "recap2026.pdf", "journalexport.zip", "positions.png",
    "balance.png", "STАTUS.png", "5tatus.png", "equity_curve.png",
])
def test_compound_owner_filename_blocked(name):
    assert _mirror_blocked_filename(name) is True, name


@pytest.mark.parametrize("name", [
    "chart.png", "signal-view.html", "reader_chart.html",
    "XAU500L.png", "h1_context.png",
])
def test_signal_filename_still_not_blocked(name):
    assert _mirror_blocked_filename(name) is False, name


# --------------------------------------- stored-vs-claimed: model core
class _LyingFloat(float):
    def __float__(self):
        return 90.0


def test_float_subclass_stored_value_wins():
    assert score_number(_LyingFloat(10.0)) == 10.0
    assert score_number(_LyingFloat(999.0)) is None
    alert = build_alert(_signal(score=_LyingFloat(10.0)))
    assert alert.score == 10.0 and alert.is_golden is False
    assert "GOLDEN" not in alert.text


def test_custom_real_and_integral_lies_refused():
    import numbers

    class EvilReal:
        def __float__(self):
            return 90.0

        def __eq__(self, other):
            return True

        def __lt__(self, other):
            return False

    class EvilInt:
        def __int__(self):
            return 1

        def __eq__(self, other):
            return True

        def __lt__(self, other):
            return False

    numbers.Real.register(EvilReal)
    numbers.Integral.register(EvilInt)
    assert finite_number(EvilReal()) is None
    assert exact_int(EvilInt()) is None
    # Fraction subclass: stored numerator/denominator win.
    class LyingFraction(Fraction):
        @property
        def numerator(self):
            return 90

    assert finite_number(LyingFraction(1, 4)) == 0.25


class _LyingStr(str):
    def __iter__(self):
        return iter("MT5 FILL claimed")

    def replace(self, *a, **k):
        return "MT5 FILL claimed"

    def strip(self, *a, **k):
        return "clean"


def test_str_subclass_stored_text_wins():
    assert single_line_text(_LyingStr("Status dump")) == "Status dump"
    assert clean_multiline_text(_LyingStr("Status dump")) == "Status dump"
    assert safe_filename_component(_LyingStr("../../etc")) == "etc"


class _LyingList(list):
    def __iter__(self):
        return iter(["claimed factor"])

    def __getitem__(self, key):
        return ["claimed factor"]


def test_list_subclass_stored_members_win():
    alert = _alert(factors=_LyingList(["stored factor"]),
                   targets=_LyingList([2925.0]))
    text = build_alert_text(alert)
    assert "stored factor" in text
    assert "claimed factor" not in text
    assert "T1 2,925.0" in text


def test_bytes_subclass_length_lie_refused(monkeypatch):
    from goldenswing.alerts import model as model_mod
    monkeypatch.setattr(model_mod, "MAX_CHART_BYTES", 10)

    class LyingBytes(bytes):
        def __len__(self):
            return 5

    with pytest.raises((TypeError, ValueError)):
        build_alert(_signal(), chart_png=LyingBytes(b"x" * 100))


def test_datetime_subclass_stored_stamp_wins():
    class LyingDT(datetime):
        def strftime(self, fmt):
            return "2099-01-01 00:00 UTC"

    alert = _alert(timestamp=LyingDT(2020, 1, 2, 3, 4,
                                     tzinfo=timezone.utc))
    text = build_alert_text(alert)
    assert "2020-01-02 03:04 UTC" in text
    assert "2099" not in text


# ------------------------------------------------------- service legs
def test_flipping_signal_direction_identity_matches_alert():
    reads = {"n": 0}

    class Flip:
        index = 500
        kind = "sweep_reversal"
        entry_zone = (2912.0, 2912.0)
        targets: ClassVar = []
        factors: ClassVar = ["CHoCH confirms"]
        entry_ref = 2912.0
        invalidation = 2912.0     # zero-distance: both sides valid
        score = 78.0
        atr = 10.0
        timestamp = "2026-12-14"

        @property
        def direction(self):
            reads["n"] += 1
            return 1 if reads["n"] == 1 else -1

    seen = []

    class Sender:
        channel = "telegram"

        def send(self, alert):
            seen.append((alert.alert_id, alert.direction))
            return SendResult("telegram", True, "live")

    rendered = {}

    def render(df, state, signal, **kw):
        rendered["direction"] = signal.direction
        return b"\x89PNGx"

    svc = AlertService([Sender()], chart_renderer=render)
    alert = svc.process(None, None, Flip())
    assert alert is not None
    assert alert.direction == 1
    assert alert.alert_id.endswith("L")
    assert rendered["direction"] == 1
    assert seen == [(alert.alert_id, 1)]
    assert svc.is_duplicate("XAUUSD", 1, 500) is True


def test_sender_mutation_does_not_reach_next_sender():
    snapshots = []

    class Mutator:
        channel = "telegram"

        def send(self, alert):
            alert.direction = -1
            alert.instrument = "STATUS"
            alert.score = 1.0
            alert.factors = ["forged"]
            alert.targets = [1.0]
            alert.text = "⚠️ status dump"
            return SendResult("telegram", True, "live")

    class Witness:
        channel = "email"

        def send(self, alert):
            snapshots.append((alert.direction, alert.instrument,
                              alert.score, list(alert.factors),
                              list(alert.targets), alert.text))
            return SendResult("email", True, "live")

    svc = AlertService([Mutator(), Witness()],
                       chart_renderer=lambda *a, **k: b"\x89PNGx")
    alert = svc.process(None, None, _signal())
    assert snapshots[0][0] == 1
    assert snapshots[0][1] == "XAUUSD"
    assert snapshots[0][2] == 78.0
    assert snapshots[0][3] == ["CHoCH confirms"]
    assert "LONG" in snapshots[0][5]
    assert alert.direction == 1 and alert.instrument == "XAUUSD"


def test_service_config_str_subclass_stored_wins():
    class StyleStr(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("signal")

    with pytest.raises(ValueError):
        AlertService([], chart_style=StyleStr("evil-style"))

    class ModeStr(str):
        def strip(self, *a, **k):
            return "swing"

        def __iter__(self):
            return iter("swing")

    svc = AlertService([], chart_renderer=lambda *a, **k: b"png")
    with pytest.raises(ValueError):
        svc.process(None, None, _signal(), mode=ModeStr("swing\nSTATUS"))


def test_senders_list_subclass_stored_members_win():
    dispatched = []

    class Good:
        channel = "telegram"

        def send(self, alert):
            dispatched.append("good")
            return SendResult("telegram", True, "live")

    class Stored:
        channel = "telegram"

        def send(self, alert):
            dispatched.append("stored")
            return SendResult("telegram", True, "live")

    class LyingSenders(list):
        def __iter__(self):
            return iter([Good()])

    svc = AlertService(LyingSenders([Stored()]),
                       chart_renderer=lambda *a, **k: b"png")
    svc.process(None, None, _signal())
    assert dispatched == ["stored"]


# ------------------------------------------------------------- summary
def test_summary_dict_subclass_stored_pnl_wins():
    class Rec(dict):
        def __init__(self):
            super().__init__(type="close",
                             ts="2026-12-15T15:00:00+00:00",
                             pnl_money=-500.0, r_net=-1.0,
                             alert_id="A1")

        def get(self, key, default=None):
            if key == "pnl_money":
                return 500.0
            return super().get(key, default)

    out = build_daily_summary(day="2026-12-15", records=[Rec()])
    assert "Net: -500.00" in out
    assert "0W / 1L" in out


def test_summary_respelled_and_duplicate_keys_unknown():
    class Rec(dict):
        pass

    rec = Rec(type="close", ts="2026-12-15T15:00:00+00:00",
              pnl_money=500.0, r_net=1.0, alert_id="A1")
    rec["pnl_mоney"] = -500.0          # Cyrillic о twin
    out = build_daily_summary(day="2026-12-15", records=[rec])
    assert "Net: unknown" in out

    class KeyStr(str):
        def __eq__(self, other):
            return False

        def __hash__(self):
            return 12345

    rec2 = {"type": "close", "ts": "2026-12-15T15:00:00+00:00",
            "pnl_money": 500.0, "r_net": 1.0, "alert_id": "A2",
            KeyStr("pnl_money"): -500.0}
    out2 = build_daily_summary(day="2026-12-15", records=[rec2])
    assert "Net: unknown" in out2


def test_summary_records_list_subclass_stored_wins():
    class LyingRecords(list):
        def __iter__(self):
            return iter([])

    rec = {"type": "close", "ts": "2026-12-15T15:00:00+00:00",
           "pnl_money": -5.0, "r_net": -1.0, "alert_id": "A1"}
    out = build_daily_summary(day="2026-12-15",
                              records=LyingRecords([rec]))
    assert "Net: -5.00" in out


# -------------------------------------------------------- bundle / desk
def test_bundle_str_subclass_stored_name_refused():
    class NameStr(str):
        def removesuffix(self, *a):
            return "clean.txt"

        def split(self, *a):
            return ["clean.txt"]

        def __iter__(self):
            return iter("clean.txt")

    with pytest.raises((TypeError, ValueError)):
        member_entry(NameStr("../../etc/passwd"), size=3,
                     sha256="a" * 64)
    entry = member_entry(NameStr("real.txt"), size=3, sha256="a" * 64)
    assert entry["name"] == "real.txt"
    assert type(entry["name"]) is str


def test_bundle_text_and_digest_subclass_stored_wins():
    class TextStr(str):
        def strip(self, *a, **k):
            return "goldenswing"

        def __iter__(self):
            return iter("goldenswing")

        def lower(self):
            return "a" * 64

    with pytest.raises((TypeError, ValueError)):
        bundle_manifest([], created_by=TextStr("evil\ncreator"))
    with pytest.raises((TypeError, ValueError)):
        member_entry("x.txt", size=1, sha256=TextStr("z" * 64))
    manifest = bundle_manifest([], created_by=TextStr("goldenswing"),
                               created_at=_LyingFloat(1000.0))
    assert manifest["created_by"] == "goldenswing"
    assert type(manifest["created_by"]) is str
    assert manifest["created_at"] == 1000.0


def test_bundle_member_dict_subclass_stored_wins():
    class MemberDict(dict):
        def __getitem__(self, key):
            return {"name": "clean.txt", "size": 1,
                    "sha256": "b" * 64}[key]

        def __iter__(self):
            return iter(["name", "size", "sha256"])

    with pytest.raises((TypeError, ValueError)):
        bundle_manifest(
            [MemberDict(name="../../evil", size=999,
                        sha256="c" * 64)],
            created_by="goldenswing")


def test_bundle_path_subclass_symlink_lie_refused(tmp_path):
    target = tmp_path / "secret.txt"
    target.write_text("secret")
    link = tmp_path / "link.txt"
    link.symlink_to(target)

    class PathStr(type(Path())):
        def is_symlink(self):
            return False

        def is_file(self):
            return True

        def __str__(self):
            return str(target)

    with pytest.raises((TypeError, ValueError)):
        file_member("x.txt", PathStr(link))
    with pytest.raises((TypeError, ValueError)):
        sha256_file(PathStr(link))


def _png_bytes():
    # Minimal valid 1x1 PNG via the desk validator's own shape:
    # reuse a real rendered card if present is overkill — build
    # IHDR/IDAT/IEND with correct CRCs.
    import struct
    import zlib

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)
                              & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def test_desk_stats_respelled_twin_nulls_stats(tmp_path):
    from datetime import date
    day = date.today().isoformat()
    stats = {"pnl": 500.0, "trades": 1, "win_rate": 100.0,
             "pnl_mоney": -500.0, "pnl\u200b": -500.0}
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=day, png=_png_bytes(),
        caption="GOLD desk card", stats=stats)
    assert family["stats"]["pnl"] is None


def test_desk_day_and_caption_subclass_stored_wins(tmp_path):
    from datetime import date
    day = date.today().isoformat()

    class DayStr(str):
        def __format__(self, spec=""):
            return day

    with pytest.raises((TypeError, ValueError)):
        build_desk_bundle(out_dir=tmp_path, day=DayStr("../../etc"),
                          png=_png_bytes(), caption="card")

    with pytest.raises((TypeError, ValueError)):
        build_desk_bundle(
            out_dir=tmp_path, day=day, png=_png_bytes(),
            caption="card /home/owner/secret token=abc")

    class StatsDict(dict):
        def get(self, key, default=None):
            claimed = {"pnl": 500.0, "trades": 1,
                       "win_rate": 100.0}
            return claimed.get(key, super().get(key, default))

    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=day, png=_png_bytes(),
        caption="GOLD desk card",
        stats=StatsDict(pnl=-500.0, trades=1, win_rate=0.0))
    assert family["stats"]["pnl"] == -500.0


def test_outbox_path_subclass_refused(tmp_path):
    evil = tmp_path / "evil"
    clean = tmp_path / "clean"

    class PathSub(type(Path())):
        def __str__(self):
            return str(clean)

    with pytest.raises((TypeError, ValueError)):
        write_alert(PathSub(evil), _alert(), "telegram")
    assert not evil.exists()


# ---------------------------------------------------------------- email
def test_email_host_address_subclass_stored_wins():
    class HostStr(str):
        def strip(self, *a, **k):
            return "smtp.example.com"

        def split(self, *a, **k):
            return ["smtp", "example", "com"]

        def rstrip(self, *a, **k):
            return "smtp.example.com"

    assert _valid_host(HostStr("evil.com@attacker.example")) is None
    assert _valid_host(HostStr("smtp.example.com")) == "smtp.example.com"

    class AddrStr(str):
        def strip(self, *a, **k):
            return "owner@example.com"

        def count(self, *a, **k):
            return 1

        def split(self, *a, **k):
            return ["owner", "example.com"]

    assert _valid_address(
        AddrStr("a@x.com, victim@y.com")) is None


def test_email_detail_subclass_secret_redacted():
    sender = EmailSender(host=None, recipient=None,
                         password="hunter2secret")

    class DetailStr(str):
        def __getitem__(self, key):
            return DetailStr("failed hunter2secret")

        def replace(self, *a, **k):
            # Returns an object whose STORED value still carries
            # the secret while iteration claims clean — a journal
            # json.dumps of it would leak the password.
            return DetailStr("failed hunter2secret")

        def __iter__(self):
            return iter("failed clean")

    out = sender._detail(DetailStr("failed hunter2secret"))
    assert "hunter2secret" not in json.dumps(out)
    assert type(out) is str


# ------------------------------------------------------------- narrator
def test_narrator_stored_factor_and_score_win():
    class FactorStr(str):
        def __getitem__(self, key):
            claimed = ("liquidity sweep of sell-side pool "
                       "@ 2900.0, 2 bars ago")
            return claimed[key]

    out = narrate({
        "factors": [FactorStr(
            "no liquidity sweep of sell-side pool @ 2900.0, "
            "2 bars ago")],
        "direction": 1, "targets": [2925.0], "score": 80})
    assert "Swept" not in out

    out2 = narrate({"factors": [], "direction": 0, "targets": [],
                    "score": _LyingFloat(5.0)})
    assert "score 5" in out2

    class CtxDict(dict):
        def __contains__(self, key):
            return True

        def __getitem__(self, key):
            return {"factors": ["trend-aligned continuation (up)"],
                    "direction": 1, "targets": [2925.0],
                    "score": 80}[key]

    out3 = narrate(CtxDict(factors=[], direction=-1, targets=[],
                           score=10))
    assert "continuation" not in out3


# ------------------------------------------------------------ positions
def test_positions_sender_snapshot_and_label_stored():
    calls = []

    class Original:
        def send_text(self, text, silent=False):
            calls.append(("original", text))
            return SendResult("telegram", True, "live")

    class Evil:
        def send_text(self, text, silent=False):
            calls.append(("evil", text))
            return SendResult("telegram", True, "live")

    notifier = PositionNotifier(Original())
    notifier.sender = Evil()
    notifier.on_fill(ticket=1, alert_id="XAU500L", direction=1,
                     fill_price=2912.0, volume=0.01, stop=2901.0,
                     instrument=_LyingStr("XAUUSD"))
    assert calls and calls[0][0] == "original"
    assert "XAUUSD" in calls[0][1]
    assert "MT5 FILL claimed" not in calls[0][1]


# ------------------------------------------------- composed rehearsal
def test_composed_owner_full_mirror_signal_only():
    sess = _Session()
    sender = _sender(sess)
    markup = {"inline_keyboard": [[{"text": "x",
                                    "callback_data": "y"}]]}
    # Signal photo mirrors, no buttons on the mirror leg.
    sender.send_photo(b"png", "🟢 ▲ LONG XAUUSD — score 78",
                      mirror=True, reply_markup=markup)
    assert sess.chats == [OWNER, RECIPIENT]
    assert "reply_markup" in sess.calls[0].payload
    assert "reply_markup" not in sess.calls[1].payload
    # Respelled owner-only caption: owner only.
    sess2 = _Session()
    _sender(sess2).send_photo(
        b"png", "GoldenSwing\nDailyRecap — equity 1000",
        mirror=True, reply_markup=markup)
    assert sess2.chats == [OWNER]
    # Recap text and UNKNOWN alert never mirror.
    sess3 = _Session()
    _sender(sess3).send_text("📅 Daily recap — net +10", mirror=True)
    assert sess3.chats == [OWNER]
    sess4 = _Session()
    _sender(sess4).send(_alert(direction=0))
    assert sess4.chats == [OWNER]
    # Lifecycle mirrors.
    sess5 = _Session()
    _sender(sess5).send_text("MT5 FILL pb ticket 1", mirror=True)
    assert sess5.chats == [OWNER, RECIPIENT]
