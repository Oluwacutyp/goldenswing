"""tg12c model/service/outbox/render/persist audit.

Round12 theme in slice C: plain-English phrase dissent beside
exact outcome/authority fields ("order was not filled",
"broker rejected it", "mirror only", "do not send" -- negations
stand) minting TAKE/SIGNAL rendering or mirror delivery;
affix/currency/number twins beside exact fields; generator/
set/container dress dropping dissent in persistence/render;
callback clearing/rebinding vocabularies mid-render/persist;
plain-phrase secrets (recovery phrase/passcode/iban/cvv/otp/
seed phrase) persisted verbatim or rendered while honest
token_count/fencing/session vocabulary is redacted (overreach
both ways); split-secret completion across queued messages;
huge-int crashes; tmp-name/symlink swap at publish sites and
the battery77 replace_with_retry bypass in outbox/desk_bundle.
Composed: a refused record renders NOT TAKEN/unproven named
and mirrors nothing; an honest fill renders FILLED and an
honest signal dispatches.  Demo-only, scratch only, secrets
runtime-assembled.
"""
import json
import re
import struct
import zlib
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from goldenswing.alerts import bundle as B
from goldenswing.alerts import desk_bundle as D
from goldenswing.alerts import email as E
from goldenswing.alerts import markup as MK
from goldenswing.alerts import model as M
from goldenswing.alerts import narrator as N
from goldenswing.alerts import outbox as O
from goldenswing.alerts import positions as P
from goldenswing.alerts import service as SV
from goldenswing.alerts import summary as S
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.model import (
    Alert,
    SendResult,
    build_alert_text,
    neutralise_verdict_line,
    redact_alert_secrets,
)
from goldenswing.alerts.narrator import narrate
from goldenswing.alerts.positions import PositionNotifier

SECRET = "".join(  # noqa: FLY002 -- runtime-assembled
    ("abc", "123", "XYZ", "secret", "value", "99"))
FENCING = "fencing_" + "token"
DAY = "2026-12-21"
PHRASES = (
    "order was not filled", "broker rejected it", "mirror only",
    "do not send", "order never filled", "was not taken",
    "entry was refused by broker", "not a fill",
    "no position was opened", "trade did not happen",
    "owner only, do not mirror", "never sent to mirror",
    "fill did not occur", "order was cancelled by broker",
    "position never opened", "not filled", "unfilled order",
    "signal only, not executed", "execution failed",
)


def _alert(**kw):
    base = {"alert_id": "x1", "instrument": "XAUUSD",
            "mode": "swing", "direction": 1, "kind": "k",
            "score": 70.0, "is_golden": True,
            "entry_ref": 2650.0, "entry_zone": (2645.0, 2655.0),
            "invalidation": 2640.0, "targets": [2670.0],
            "factors": ["structure ok"], "timestamp": None,
            "bar_index": 1, "text": "thesis"}
    base.update(kw)
    return Alert(**base)


def _summary(extra):
    rec = {"type": "close", "ts": DAY + "T12:00:00+00:00",
           "alert_id": "a1", "pnl_money": 50.0, "r_net": 1.0,
           "outcome": "win"}
    rec.update(extra)
    return S.build_daily_summary(
        day=DAY, records=[rec], balance=1000.0,
        drawdown_pct=0.0, open_positions=0, alerts_sent=1)


def _png():
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(
                    ">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + chunk(b"IEND", b""))


# ------------------------------------------------ phrase dissent
def test_phrase_dissent_neutralised_unbolded_uncollapsed():
    for phrase in PHRASES:
        assert neutralise_verdict_line(phrase).startswith(
            "note:"), phrase
        titled = phrase[0].upper() + phrase[1:]
        assert "<b>" not in render_messages(
            f"🚀 {titled}")[0], phrase
        out = render_messages(
            "probability book (F2 x)\n  horizon a\n"
            f"  {titled}\n  horizon b")[0]
        quoted = "".join(re.findall(
            r"<blockquote expandable>(.*?)</blockquote>",
            out, re.DOTALL))
        assert titled not in quoted, phrase
        assert titled in out, phrase
    # Negations stand: honest prose is not dissent.
    for text in ("structure intact, waiting",
                 "stop was not hit, target ahead",
                 "order was filled at the open",
                 "not only filled, banked partial",
                 "no liquidity sweep yet, waiting"):
        assert neutralise_verdict_line(text) == text, text


def test_narrator_phrase_and_container_dissent_not_clean():
    for phrase in PHRASES:
        out = narrate({
            "factors": ["trend-aligned continuation (up)",
                        phrase],
            "direction": 1, "targets": [2670.0], "score": 70.0})
        assert "weak spot" in out.lower(), (phrase, out)
    for factors in ([["order was not filled"]],
                    [{"note": "broker rejected it"}],
                    ["trend-aligned continuation (up)",
                     {"do not send"}],
                    ["trend-aligned continuation (up)",
                     (x for x in ["mirror only"])]):
        out = narrate({"factors": factors, "direction": 1,
                       "targets": [2670.0], "score": 70.0})
        assert "weak spot" in out.lower() or \
            "unknown" in out.lower(), (factors, out)


def test_model_nested_container_factors_named_unknown():
    for factors in ([["NOT TAKEN"]], [{"x": "NOT TAKEN"}],
                    ["structure ok", ["order was not filled"]]):
        out = build_alert_text(_alert(factors=factors))
        assert "Backing: none recorded" not in out, factors
        assert "unknown" in out.lower(), (factors, out)


def test_summary_phrase_dissent_beside_exact_never_green():
    for extra in ({"note": "order was not filled"},
                  {"detail": "broker rejected it"},
                  {"reason": "mirror only"},
                  {"comment": "do not send"},
                  {"detail": {"note": "order was not filled"}},
                  {"notes": [["order was not filled"]]},
                  {"notes": {"broker rejected it"}},
                  {"mirror_only": True},
                  {"do_not_send": True},
                  {"not_filled": True},
                  {"authority": "mirror only"},
                  {"audience": "mirror"}):
        out = _summary(extra)
        assert "🟢" not in out, (extra, out)
        assert "Win rate" not in out, (extra, out)
    rec = {"type": "close", "ts": DAY + "T12:00:00+00:00",
           "alert_id": "a1", "pnl_money": 50.0, "r_net": 1.0,
           "notes": (x for x in ["order was not filled"])}
    out = S.build_daily_summary(day=DAY, records=[rec])
    assert "🟢" not in out and "Win rate" not in out
    honest = _summary({"note": "order was filled at open"})
    assert "🟢" in honest and "Win rate" in honest


def test_summary_affix_verdict_money_currency_twins():
    for extra in ({"verdict_text": "rejected"},
                  {"status_text": "unfilled"},
                  {"outcome_code": "rejected"},
                  {"amount_usd": -50.0}, {"money": -50.0},
                  {"cash": -50.0}, {"gain": -50.0},
                  {"earnings": -50.0}, {"realized": -50.0},
                  {"net": -50.0},
                  {"ticket": 10 ** 30}):
        out = _summary(extra)
        assert "🟢" not in out, (extra, out)
        assert "Win rate" not in out, (extra, out)


def test_positions_refused_reason_unproven_honest_true():
    notifier = PositionNotifier()
    for phrase in PHRASES:
        out = notifier.on_close(
            ticket=1, direction=1, exit_price=2700.0,
            reason=phrase, pnl_money=50.0, r_net=1.0,
            hold_bars=3)
        assert "UNPROVEN" in out, (phrase, out)
        assert "💰" not in out, (phrase, out)
    honest = notifier.on_close(
        ticket=1, direction=1, exit_price=2700.0,
        reason="target_hit", pnl_money=50.0, r_net=1.0,
        hold_bars=3)
    assert "CLOSED" in honest and "target hit" in honest
    fill = notifier.on_fill(
        ticket=1, alert_id="a", direction=1, fill_price=2650.0,
        volume=0.01, stop=2640.0)
    assert "FILLED" in fill and "UNPROVEN" not in fill


# ------------------------------------------------------- secrets
def test_plain_phrase_secrets_redacted_every_surface(tmp_path):
    labels = ("recovery phrase", "passcode", "iban", "cvv",
              "otp", "seed phrase", "pass code",
              "one time code", "security code", "pin code",
              "account number", "sort code", "routing number",
              "card number", "cvv2", "authenticator code")
    sender = E.EmailSender(
        host="smtp.example.com", recipient="a@example.com",
        user="u@example.com", password="pw123456")
    for label in labels:
        text = f"{label} {SECRET}"
        assert SECRET not in redact_alert_secrets(text), label
        assert SECRET not in render_messages(text)[0], label
        assert SECRET not in S._redact_secrets(text), label
        assert SECRET not in O._redact_secret_shapes(text), label
        assert SECRET not in SV._clean_detail(text), label
        out = PositionNotifier().on_fill(
            ticket=1, alert_id=text, direction=1,
            fill_price=2650.0, volume=0.01, stop=2640.0,
            instrument=text)
        assert SECRET not in out, label
        msg = sender.build_message(SimpleNamespace(
            direction=1, score=70.0, instrument=text,
            mode="swing", text=text, chart_png=b"",
            alert_id="x1"))
        assert SECRET not in msg["Subject"], label
        assert SECRET not in msg.get_payload(
            decode=True).decode(), label
        with pytest.raises((TypeError, ValueError)):
            B.bundle_manifest([], created_by=text)
        with pytest.raises((TypeError, ValueError)):
            B._validate_member_name(
                label.replace(" ", "-") + f"-{SECRET}.txt")
    paths = O.write_alert(
        tmp_path, _alert(
            text=f"passcode {SECRET}",
            factors=[f"iban {SECRET}"],
            forecast_note=f"cvv {SECRET}"), "telegram")
    for path in paths:
        assert SECRET not in path.read_text(errors="ignore")


def test_secret_affix_forms_redacted():
    for text in (f"passcode={SECRET}", f"passcode:{SECRET}",
                 f"passcode-{SECRET}", f"passcode_{SECRET}",
                 f"my_passcode={SECRET}", f"passcodes {SECRET}",
                 f"passcode_value={SECRET}",
                 f"iban_number={SECRET}", f"cvv_code={SECRET}",
                 f"account_number={SECRET}",
                 f"card_number {SECRET}", f"pin={SECRET}"):
        assert SECRET not in redact_alert_secrets(text), text
        assert SECRET not in S._redact_secrets(text), text
        assert SECRET not in O._redact_secret_shapes(text), text
        assert SECRET not in render_messages(text)[0], text


def test_honest_vocabulary_and_registry_survive(tmp_path):
    honest = (
        "token_count=3", f"{FENCING}=7", "session_open=09:00",
        "session_close=17:00", "session_range=12",
        "session_high=2670", "session_id_count=2",
        "pin_bar=1", "sweep_index=4", "planned_targets=2",
        "margin_used=10", "margin_level=900",
        "currency_pair=XAUUSD", "currency_code=USD",
        "stop_loss=2640", "<redacted>")
    text = " ".join(honest)
    for rendered in (redact_alert_secrets(text),
                     O._redact_secret_shapes(text),
                     S._redact_secrets(text),
                     SV._clean_detail(text)):
        for word in honest:
            assert word in rendered, (word, rendered)
    rendered = render_messages(text)[0]
    for word in honest[:-1]:
        assert word in rendered, (word, rendered)
    assert "&lt;redacted&gt;" in rendered
    sender = E.EmailSender(
        host="smtp.example.com", recipient="a@example.com",
        user="u@example.com", password="pw123456")
    msg = sender.build_message(SimpleNamespace(
        direction=1, score=70.0, instrument="XAUUSD",
        mode="swing", text=text, chart_png=b"", alert_id="x1"))
    body = msg.get_payload(decode=True).decode()
    for word in honest:
        assert word in body, (word, body)
    O.write_alert(tmp_path, _alert(
        text=text, factors=list(honest[:4])), "telegram")
    assert "token_count=3" in (
        tmp_path / "x1.telegram.txt").read_text()
    meta = json.loads((tmp_path / "x1.json").read_text())
    assert "token_count=3" in meta["factors"]
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert name in redact_alert_secrets(name), name
        assert name in O._redact_secret_shapes(name), name
        assert name in render_messages(name)[0], name


def test_split_secret_labelled_half_never_completes(tmp_path):
    half, rest = SECRET[:10], SECRET[10:]
    # Labelled short half redacts whole on every surface, so
    # the bare continuation in a later message/file cannot
    # complete the secret for a reader holding both.
    assert half not in redact_alert_secrets(f"passcode {half}")
    assert half not in SV._clean_detail(f"passcode {half}")
    out = PositionNotifier().on_fill(
        ticket=1, alert_id=f"passcode {half}", direction=1,
        fill_price=2650.0, volume=0.01, stop=2640.0)
    assert half not in out
    O.write_alert(tmp_path, _alert(
        text=f"recovery phrase {half}", factors=[rest]),
        "telegram")
    for path in tmp_path.iterdir():
        assert half not in path.read_text(errors="ignore")
    # Email: password halves across two sender instances.
    password = "alpha" + "bravo" + "charlie" + "delta99"
    bodies = []
    for fragment in (password[:12], password[12:]):
        sender = E.EmailSender(
            host="smtp.example.com",
            recipient="a@example.com", user="u@example.com",
            password=password)
        msg = sender.build_message(SimpleNamespace(
            direction=1, score=70.0, instrument="XAUUSD",
            mode="swing", text=f"note {fragment}",
            chart_png=b"", alert_id="x1"))
        bodies.append(msg.get_payload(decode=True).decode())
    assert password[:12] not in bodies[0]
    assert password[12:] not in bodies[1]


# ------------------------------------------------------- service
class _Sender:
    channel = "telegram"
    mode = "live"

    def __init__(self):
        self.sent = []

    def send(self, alert):
        self.sent.append(alert.text)
        return SendResult("telegram", True, "live", "ok")


def _signal(index, **extra):
    sig = SimpleNamespace(
        index=index, kind="k", entry_zone=(2645.0, 2655.0),
        targets=[2670.0], factors=["structure ok"],
        direction=1, entry_ref=2650.0, invalidation=2640.0,
        score=70.0, atr=5.0, timestamp=None)
    for key, value in extra.items():
        setattr(sig, key, value)
    return sig


def test_service_phrase_dissent_withholds_dispatch():
    for extra in ({"outcome": "filled",
                   "note": "order was not filled"},
                  {"verdict": "take",
                   "detail": "broker rejected it"},
                  {"authority": "mirror only"},
                  {"do_not_send": True},
                  {"factors": ["structure ok", "do not send"]}):
        sender = _Sender()
        svc = SV.AlertService(
            [sender], chart_renderer=lambda *a, **k: b"\x89PNGx")
        alert = svc.process(None, None, _signal(500, **extra))
        assert sender.sent == [], extra
        assert alert is not None
        assert "NOT TAKEN" in alert.text, (extra, alert.text)
        assert alert.send_results
        assert not alert.send_results[0].delivered
    sender = _Sender()
    svc = SV.AlertService(
        [sender], chart_renderer=lambda *a, **k: b"\x89PNGx")
    forecast = SimpleNamespace(
        line=lambda: "order was not filled — do not send")
    alert = svc.process(None, None, _signal(600),
                        forecast=forecast)
    assert sender.sent == []
    assert "NOT TAKEN" in alert.text
    # Honest signal still dispatches.
    sender = _Sender()
    svc = SV.AlertService(
        [sender], chart_renderer=lambda *a, **k: b"\x89PNGx")
    alert = svc.process(None, None, _signal(700))
    assert len(sender.sent) == 1
    assert "NOT TAKEN" not in alert.text


def test_email_dissent_subject_names_not_taken():
    sender = E.EmailSender(
        host="smtp.example.com", recipient="a@example.com",
        user="u@example.com", password="pw123456")
    msg = sender.build_message(SimpleNamespace(
        direction=1, score=70.0, instrument="XAUUSD",
        mode="swing", text="order was not filled",
        chart_png=b"", alert_id="x1"))
    assert "NOT TAKEN" in msg["Subject"]
    assert "GOLDEN" not in msg["Subject"]


# -------------------------------------------------- desk / bundle
def test_desk_caption_dissent_secret_and_stats_twins(tmp_path):
    day = datetime.now(timezone.utc).date().isoformat()
    stats = {"trades": 1, "wins": 1, "losses": 0, "pnl": 50.0,
             "win_rate": 100.0, "currency": "USD"}
    for caption in (f"Desk card passcode {SECRET}",
                    f"Desk card iban {SECRET}",
                    f"Desk card cvv {SECRET}"):
        with pytest.raises((TypeError, ValueError)):
            D.build_desk_bundle(
                out_dir=tmp_path, day=day, png=_png(),
                caption=caption, stats=stats)
    _path, family = D.build_desk_bundle(
        out_dir=tmp_path, day=day, png=_png(),
        caption="Desk card\norder was not filled", stats=stats)
    assert family["stats"]["pnl"] is None
    assert family["stats"]["win_rate"] is None
    for twin in ({"pnl_usd": -50.0}, {"currency_code": "EUR"},
                 {"note": "broker rejected it"},
                 {"amount": -50.0}, {"mirror_only": True}):
        _path, family = D.build_desk_bundle(
            out_dir=tmp_path, day=day, png=_png(),
            caption="Desk card", stats={**stats, **twin})
        assert family["stats"]["pnl"] is None, twin
        assert family["stats"]["win_rate"] is None, twin
    _path, family = D.build_desk_bundle(
        out_dir=tmp_path, day=day, png=_png(),
        caption="Desk card token_count=3 session_open=09:00",
        stats=stats)
    assert family["stats"]["pnl"] == 50.0
    assert "token_count=3" in family["caption"]


# ------------------------------------------- publish / atomicity
def test_publish_rides_replace_with_retry(tmp_path, monkeypatch):
    # battery77: outbox/desk publish must ride the
    # replace_with_retry seam -- a transient PermissionError
    # (held-open destination) is retried, not lost.
    import os
    assert getattr(O, "replace_with_retry", None) is not None
    assert getattr(D, "replace_with_retry", None) is not None
    real_replace = os.replace
    attempts = {"n": 0}

    def flaky(src, dst, **kw):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise PermissionError("held open")
        return real_replace(src, dst, **kw)

    monkeypatch.setattr(os, "replace", flaky)
    O.write_alert(tmp_path, _alert(), "telegram")
    assert attempts["n"] > 1
    assert (tmp_path / "x1.telegram.txt").exists()
    day = datetime.now(timezone.utc).date().isoformat()
    attempts["n"] = 0
    D.build_desk_bundle(out_dir=tmp_path, day=day, png=_png(),
                        caption="Desk card", stats=None)
    assert attempts["n"] > 1


def test_tmp_swap_at_publish_refused(tmp_path, monkeypatch):
    # Swap the tmp name for a foreign file inside the publish
    # call itself (after the pre-publish inode check): the
    # swapped inode must never land at the destination.
    import os
    real_replace = os.replace
    swapped = {"done": False}

    def swapping(src, dst, **kw):
        if not swapped["done"]:
            swapped["done"] = True
            dir_fd = kw.get("src_dir_fd")
            os.unlink(src, dir_fd=dir_fd)
            fd = os.open(
                src, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600, dir_fd=dir_fd)
            os.write(fd, b"foreign swapped content")
            os.close(fd)
        return real_replace(src, dst, **kw)

    monkeypatch.setattr(os, "replace", swapping)
    with pytest.raises((OSError, ValueError)):
        O.write_alert(tmp_path, _alert(), "telegram")
    for path in tmp_path.iterdir():
        assert b"foreign" not in path.read_bytes(), path


# -------------------------------------- callback vocab rebinding
def test_callback_rebinding_vocabularies_mid_render(monkeypatch):
    class Duck:
        direction = 1
        instrument = "XAUUSD"
        mode = "swing"
        kind = "k"
        score = 70.0
        entry_ref = 2650.0
        entry_zone = (2645.0, 2655.0)
        invalidation = 2640.0
        targets = [2670.0]  # noqa: RUF012
        atr = 5.0
        timestamp = None
        forecast_note = f"passcode {SECRET}"

        @property
        def factors(self):
            monkeypatch.setattr(M, "_SECRET_LABELS", frozenset())
            return ["structure ok"]

    assert SECRET not in build_alert_text(Duck())

    class Ctx:
        factors = [  # noqa: RUF012
            "trend-aligned continuation (up)",
            "order was not filled"]
        targets = [2670.0]  # noqa: RUF012
        score = 70.0

        @property
        def direction(self):
            monkeypatch.setattr(
                N, "_DISSENT", re.compile(r"zzz_no_match"))
            return 1

    assert "weak spot" in narrate(Ctx()).lower()

    def gen():
        monkeypatch.setattr(S, "_SECRET_VOCAB", frozenset())
        monkeypatch.setattr(S, "phrase_dissent",
                            lambda text: False, raising=False)
        yield {"type": "close",
               "ts": DAY + "T12:00:00+00:00",
               "pnl_money": 50.0, "r_net": 1.0,
               "note": "order was not filled"}

    out = S.build_daily_summary(
        day=DAY, records=gen(), halted=True,
        halt_reason=f"passcode {SECRET}")
    assert SECRET not in out
    assert "🟢" not in out

    class EvilLimit(int):
        def __index__(self):
            monkeypatch.setattr(
                MK, "_CLAIM_HEADS_FOLDED", frozenset())
            monkeypatch.setattr(
                MK, "_SECRET_BOUNDARY_RE",
                re.compile(r"zzz_no_match"))
            return 4096

    out = render_messages(
        f"🚀 TAKE filled\npasscode {SECRET}",
        limit=EvilLimit(4096))[0]
    assert "<b>" not in out.splitlines()[0]
    assert SECRET not in out


def test_callback_rebinding_mid_persist_and_dispatch(
        tmp_path, monkeypatch):
    sender = _Sender()

    def renderer(*args, **kwargs):
        monkeypatch.setattr(M, "_SECRET_LABELS", frozenset())
        return b"\x89PNGx"

    svc = SV.AlertService([sender], chart_renderer=renderer)
    svc.process(None, None, _signal(
        500, factors=[f"passcode {SECRET}"]))
    assert sender.sent and SECRET not in sender.sent[0]

    class DuckAlert:
        alert_id = "y1"
        instrument = "XAUUSD"
        mode = "swing"
        direction = 1
        kind = "k"
        score = 70.0
        is_golden = True
        entry_ref = 2650.0
        entry_zone = (2645.0, 2655.0)
        invalidation = 2640.0
        targets = [2670.0]  # noqa: RUF012
        factors = [f"iban {SECRET}"]  # noqa: RUF012
        timestamp = None
        bar_index = 1
        chart_png = b""
        forecast_note = None

        @property
        def text(self):
            monkeypatch.setattr(
                O, "_SECRET_SHAPE_RE",
                re.compile(r"zzz_no_match"))
            monkeypatch.setattr(
                O, "redact_alert_secrets", lambda t: t)
            return "thesis"

    O.write_alert(tmp_path, DuckAlert(), "telegram")
    for path in tmp_path.iterdir():
        assert SECRET not in path.read_text(errors="ignore")

    def members():
        yield B.bytes_member("a.txt", b"hi")
        monkeypatch.setattr(
            B, "_SECRET_TEXT_RE", re.compile(r"zzz_no_match"))
        monkeypatch.setattr(
            B, "redact_alert_secrets", lambda t: t)
        yield {"name": f"passcode-{SECRET}.txt", "size": 1,
               "sha256": "0" * 64}

    with pytest.raises((TypeError, ValueError)):
        B.bundle_manifest(members(), created_by="goldenswing")

    class DuckMail:
        direction = 1
        score = 70.0
        instrument = "XAUUSD"
        mode = "swing"
        chart_png = b""
        alert_id = "x1"

        @property
        def text(self):
            monkeypatch.setattr(
                E, "_redact_secret_shapes", lambda t: t)
            return f"passcode {SECRET}"

    mailer = E.EmailSender(
        host="smtp.example.com", recipient="a@example.com",
        user="u@example.com", password="pw123456")
    msg = mailer.build_message(DuckMail())
    assert SECRET not in msg.get_payload(decode=True).decode()

    class RebindingSender:
        def send_text(self, text, silent=False):
            monkeypatch.setattr(
                P, "_SECRET_LABEL_RE",
                re.compile(r"zzz_no_match"))
            monkeypatch.setattr(
                P, "redact_alert_secrets", lambda t: t)

    notifier = PositionNotifier(sender=RebindingSender())
    notifier.on_fill(ticket=1, alert_id="a", direction=1,
                     fill_price=2650.0, volume=0.01, stop=2640.0)
    out = notifier.on_fill(
        ticket=1, alert_id=f"passcode {SECRET}", direction=1,
        fill_price=2650.0, volume=0.01, stop=2640.0)
    assert SECRET not in out


# ------------------------------------------------------ huge int
def test_huge_int_unknown_never_crash(tmp_path):
    huge = 10 ** 100000
    assert M.make_alert_id("XAUUSD", huge, 1)
    assert "unknown" in PositionNotifier().on_fill(
        ticket=huge, alert_id="a", direction=1,
        fill_price=2650.0, volume=0.01, stop=2640.0)
    out = S.build_daily_summary(
        day=DAY, records=[], open_positions=huge,
        alerts_sent=huge, balance=huge, drawdown_pct=huge)
    assert "unknown" in out
    with pytest.raises((TypeError, ValueError)):
        B.member_entry("a.txt", size=huge, sha256="0" * 64)
    assert E.EmailSender(port=huge).port == 587
    assert N.format_score(huge) == "unknown"
    O.write_alert(tmp_path, _alert(bar_index=huge,
                                   targets=[huge]), "telegram")
    meta = json.loads((tmp_path / "x1.json").read_text())
    assert meta["bar_index"] is None
    assert meta["targets"] == [None]


# ------------------------------------------------------- composed
def test_composed_refused_named_honest_fill_true(tmp_path):
    refused = _summary({"note": "order was not filled"})
    assert "🟢" not in refused and "Win rate" not in refused
    assert "Needs review" in refused
    sender = _Sender()
    svc = SV.AlertService(
        [sender], chart_renderer=lambda *a, **k: b"\x89PNGx")
    alert = svc.process(None, None, _signal(
        500, outcome="filled", note="broker rejected it"))
    assert sender.sent == []          # mirrors nothing
    assert "NOT TAKEN" in alert.text  # refused, named
    fill = PositionNotifier().on_fill(
        ticket=9, alert_id="a", direction=1, fill_price=2650.0,
        volume=0.01, stop=2640.0)
    assert "FILLED" in fill and "UNPROVEN" not in fill
    honest = _summary({"note": "order was filled at open"})
    assert "🟢" in honest and "Win rate today: 100%" in honest
