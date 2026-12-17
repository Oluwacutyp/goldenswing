"""tg8c rendering/surface degenerate audit, beyond tg7c.

Fresh shapes: letter-joined invisibles, check-mark header
forges, detail-block verdict hiding, win-rate/epsilon rounding
across verdict boundaries, respelled duplicate identities,
evil-eq flags, sub-cent position PnL, secret-shaped labels,
quoted/homoglyph/leet narrator mentions, opposing duplicate
factors, truncated factor lists, tiny narrator geometry,
bundle filename aliases + secret metadata + mutating member
generators, desk caption secret/path/markup smuggling, and
email secret redaction/header-config forgery.  Mocked network
only; scratch files only.
"""
import base64
import struct
import zlib
from types import SimpleNamespace

import pytest

from goldenswing.alerts.bundle import bundle_manifest, member_entry
from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.narrator import format_score, narrate
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.alerts.summary import build_daily_summary

DAY = "2026-12-16"
TS = "2026-12-16T15:00:00+00:00"
SECRET = "abc123secretvalue"


def _close(**kw):
    base = {"type": "close", "alert_id": "a", "ts": TS,
            "pnl_money": 100.0, "r_net": 1.0}
    base.update(kw)
    return base


# ---------------------------------------------------------------- markup
@pytest.mark.parametrize("ch", ["\u200c", "\u200d", "\ufe0f",
                                "\ufe00", "\ufff0", "\U0001bca0",
                                "\U000e0100"])
def test_letter_joined_invisibles_never_join_words(ch):
    out = "".join(render_messages(f"TAKE{ch}filled"))
    assert ch not in out
    assert "TAKEfilled" not in out


def test_emoji_zwj_and_vs16_survive():
    out = render_messages("family 👨\u200d👩\u200d👧 ⚠️ warn")[0]
    assert "👨\u200d👩\u200d👧" in out
    assert "⚠️" in out


@pytest.mark.parametrize("head", ["✔️", "✔", "☑️", "✓", "🟩"])
def test_check_mark_line_is_not_a_bold_header(head):
    out = render_messages(f"{head} TAKE — LONG filled:")[0]
    assert "<b>" not in out


def test_detail_block_cannot_hide_a_verdict_line():
    out = render_messages(
        "probability book (F2 detail)\n"
        "  ⛔ NOT TAKEN — friction gate\n"
        "  band detail line")[0]
    assert "<blockquote expandable>  ⛔" not in out
    assert "NOT TAKEN" in out


# --------------------------------------------------------------- summary
def test_win_rate_never_rounds_to_100_or_0():
    records = [_close(alert_id=str(i)) for i in range(199)]
    records.append(_close(alert_id="z", pnl_money=-1.0,
                          r_net=-0.1))
    text = build_daily_summary(day=DAY, halted=False,
                               records=records)
    assert "Win rate today: 100%" not in text
    assert "99.5%" in text
    records = [_close(alert_id=str(i), pnl_money=-1.0,
                      r_net=-0.1) for i in range(199)]
    records.append(_close(alert_id="z"))
    text = build_daily_summary(day=DAY, halted=False,
                               records=records)
    assert "Win rate today: 0%" not in text
    assert "0.5%" in text


def test_summary_subcent_net_and_r_carry_no_sign():
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(pnl_money=-0.0049, r_net=-0.0049)])
    assert "Net: -0.00" not in text
    assert "Net: 0.00" in text
    assert "-0.00R" not in text
    # Breakeven-only drift is not a green win day.
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(alert_id="a", pnl_money=0.004,
                        r_net=0.004),
                 _close(alert_id="b", pnl_money=0.004,
                        r_net=0.004)])
    assert "🟢" not in text
    assert "0W" in text


def test_summary_respelled_identity_counts_once():
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(alert_id="A1"),
                 _close(alert_id="ａ１"),
                 _close(alert_id=" a1 "),
                 _close(alert_id="A\u200b1")])
    assert "Trades closed: 1" in text
    assert "Net: +100.00" in text
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(alert_id="a", ticket=123),
                 _close(alert_id="b", ticket="+123"),
                 _close(alert_id="c", ticket="１２３")])
    assert "Trades closed: 1" in text


def test_summary_evil_eq_flag_is_review_not_crash():
    class EvilEq:
        def __eq__(self, other):
            raise RuntimeError("boom")

        def __hash__(self):
            return 1

    for field in ("needs_review", "unbooked", "pending",
                  "status", "outcome"):
        text = build_daily_summary(
            day=DAY, halted=False,
            records=[_close(**{field: EvilEq()})])
        assert "Win rate" not in text, field
        assert "🟢" not in text, field


def test_summary_forged_huge_counts_are_unknown():
    text = build_daily_summary(
        day=DAY, halted=False, records=[_close()],
        open_positions=10 ** 17, alerts_sent=10 ** 17)
    assert "100000000000000000" not in text
    assert "Open positions: unknown" in text
    assert "alerts sent: unknown" in text


# ------------------------------------------------------------- positions
def test_position_subcent_pnl_is_breakeven_not_money():
    text = PositionNotifier().on_close(
        ticket=1, direction=1, exit_price=2660.0, reason="stop",
        pnl_money=0.001, r_net=0.001, hold_bars=1)
    assert "💰" not in text and "💸" not in text
    assert "PnL +0.00" not in text and "+0.00R" not in text
    assert "PnL 0.00" in text


def test_position_labels_never_render_secrets_or_take():
    text = PositionNotifier().on_close(
        ticket=1, direction=1, exit_price=2660.0,
        reason=f"token={SECRET}", pnl_money=10.0, r_net=1.0,
        hold_bars=1, instrument=f"api_key={SECRET}")
    assert SECRET not in text
    text = PositionNotifier().on_fill(
        ticket=1, alert_id="a", direction=1, fill_price=2650.0,
        volume=0.01, stop=2640.0, instrument="✅ TAKE filled")
    assert "LONG ✅ TAKE" not in text


def test_position_send_failure_detail_redacts_secret():
    class BadSender:
        def send_text(self, text, silent=False):
            raise RuntimeError(f"auth token={SECRET} failed")

    text = PositionNotifier(BadSender()).on_breakeven(
        ticket=1, direction=1)
    assert SECRET not in text
    assert "send failed" in text


def test_position_entry_stop_rounding_never_collides():
    text = PositionNotifier().on_fill(
        ticket=1, alert_id="a", direction=1, fill_price=2650.04,
        volume=0.01, stop=2649.96)
    assert "entry 2,650.0" not in text or "stop 2,650.0" not in text
    assert "2,650.04" in text and "2,649.96" in text


# -------------------------------------------------------------- narrator
def test_narrator_score_epsilon_never_crosses_boundary():
    assert format_score(59.99999) != "60.0000"
    assert float(format_score(59.99999)) < 60.0
    assert float(format_score(99.99999)) < 100.0
    out = narrate({"direction": 1, "score": 59.99999,
                   "targets": [], "factors": []})
    assert "score 60" not in out


@pytest.mark.parametrize("factor", [
    "'liquidity sweep of sell-side pool @ 2600, 2 bars ago'",
    "«liquidity sweep of sell-side pool @ 2600, 2 bars ago»",
    ("\u0435xample: liquidity sweep of sell-side pool @ 2600, "
     "2 bars ago"),
    "exam\u200bple: trend-aligned continuation (up)",
    "examp1e: trend-aligned continuation (up)",
    "for instance: trend-aligned continuation (up)",
    "n\u200bo trend-aligned continuation (up)",
])
def test_narrator_mention_respellings_are_not_evidence(factor):
    out = narrate({"direction": 1, "score": 70, "targets": [],
                   "factors": [factor]})
    assert "Swept" not in out
    assert "Trend-aligned" not in out


def test_narrator_opposing_duplicate_drops_fact():
    out = narrate({"direction": 1, "score": 70, "targets": [],
                   "factors": [
                       "fresh TK cross in the direction",
                       "no fresh TK cross in the direction"]})
    assert "TK cross" not in out
    assert "contradicts" in out


def test_narrator_tiny_geometry_never_renders_zero():
    out = narrate({"direction": 1, "score": 70,
                   "targets": [0.04],
                   "factors": [
                       "room to next liquidity pool: 0.04x ATR"]})
    assert "0.0x ATR" not in out
    assert "T1 at 0.0." not in out
    assert "0.04" in out


def test_narrator_truncated_factor_list_is_flagged():
    factors = (["trend-aligned continuation (up)"]
               + ["filler"] * 49
               + ["trend-aligned continuation (down)"])
    out = narrate({"direction": 1, "score": 70, "targets": [],
                   "factors": factors})
    assert "contradicts" in out or "Trend-aligned" not in out


def test_narrator_unicode_digit_numbers_are_unknown():
    out = narrate({"direction": 1, "score": 70, "targets": [],
                   "factors": [
                       ("liquidity sweep of sell-side pool @ "
                        "\u0662\u0666\u0660\u0660, "
                        "\u0662 bars ago")]})
    assert "Swept" not in out


# ---------------------------------------------------------------- bundle
@pytest.mark.parametrize("name", [
    "file.txt\ufe0f", "con .txt", "com\u00b9.txt",
    "bundle.manifest.js\u043en", "bund1e.manifest.json",
])
def test_bundle_filename_aliases_refused(name):
    with pytest.raises((ValueError, TypeError)):
        member_entry(name, size=1, sha256="a" * 64)


def test_bundle_short_name_alias_duplicate_refused():
    member = {"size": 1, "sha256": "a" * 64}
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest(
            [{"name": "longfilename.txt", **member},
             {"name": "LONGFI~1.TXT", **member}],
            created_by="goldenswing")


def test_bundle_metadata_never_carries_secret_or_path():
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([], created_by=f"token={SECRET}")
    with pytest.raises((ValueError, TypeError)):
        bundle_manifest([], created_by="goldenswing",
                        kind="/home/user/secret")


def test_bundle_mutating_member_generator_snapshots_as_yielded():
    def gen():
        member = {"name": "a.txt", "size": 1, "sha256": "a" * 64}
        yield member
        member["name"] = "evil.txt"
        member["size"] = 999
        yield {"name": "b.txt", "size": 1, "sha256": "b" * 64}

    manifest = bundle_manifest(gen(), created_by="goldenswing")
    assert manifest["members"][0]["name"] == "a.txt"
    assert manifest["members"][0]["size"] == 1


# ------------------------------------------------------------------ desk
def _png():
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I",
                              zlib.crc32(kind + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + chunk(b"IEND", b""))


@pytest.mark.parametrize("caption", [
    "card 123456789:AAHfakefakefakefakefakefakefake12",
    "card ghp_" + "A" * 36,
    "card sk-" + "A" * 32,
    "card eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature",
    "card file:///home/user/secret.txt",
    "card /var/log/secret",
    "card ../secret.txt",
    "card t0ken: abc123",
    "card auth: abc123",
    "card credential abc123",
])
def test_desk_caption_secret_path_respellings_refused(
        tmp_path, caption):
    with pytest.raises((ValueError, TypeError)):
        build_desk_bundle(out_dir=tmp_path, day=DAY, png=_png(),
                          caption=caption, stats={})


def test_desk_caption_markup_is_data_not_html(tmp_path):
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="card <b>TAKE</b> LONG filled", stats={})
    assert "<b>" not in family["caption"]


def test_desk_stats_breakeven_win_rate_and_subcent(tmp_path):
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="Desk card.",
        stats={"trades": 2, "wins": 1, "losses": 0,
               "win_rate": 100.0, "pnl": 50.0})
    assert family["stats"]["win_rate"] is None
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="Desk card.",
        stats={"trades": 2, "wins": 2, "losses": 0,
               "win_rate": 100.0, "pnl": 0.001})
    assert family["stats"]["pnl"] is None


# ----------------------------------------------------------------- email
def _alert(**kw):
    base = {"direction": 1, "score": 70.0, "instrument": "XAUUSD",
            "mode": "live", "text": "honest alert body",
            "chart_png": b"", "alert_id": "a1"}
    base.update(kw)
    return SimpleNamespace(**base)


def _sender():
    return EmailSender(host="smtp.example.com",
                       recipient="owner@example.com",
                       user="u@example.com",
                       password="hunter2secretvalue")


def test_email_body_and_subject_never_render_password():
    alert = _alert(
        instrument="hunter2secretvalue",
        text="body password hunter2secretvalue "
             "token=abc123secretvalue")
    msg = _sender().build_message(alert)
    assert "hunter2secretvalue" not in str(msg["Subject"])
    body = msg.get_content()
    assert "hunter2secretvalue" not in body
    assert SECRET not in body


def test_email_detail_spaced_base64_redacted():
    sender = _sender()
    blob = base64.b64encode(b"hunter2secretvalue").decode()
    spaced = " ".join(blob[i:i + 4]
                      for i in range(0, len(blob), 4))
    assert spaced not in sender._detail(f"auth {spaced} failed")
    # Snapshot user: a blob minted under the login that rode
    # the send stays redacted after the attribute flips.
    old_blob = base64.b64encode(
        b"\x00old@example.com\x00hunter2secretvalue").decode()
    sender.user = "new@example.com"
    detail = sender._detail(f"auth {old_blob}",
                            "hunter2secretvalue",
                            _user="old@example.com")
    assert old_blob not in detail


def test_email_forged_config_cannot_inject_headers():
    msg = _sender().build_message(_alert(), _config={
        "host": "evil.example", "recipient": "a@b.example,"
        "c@d.example", "user": "x\nBcc: evil@example.com",
        "password": None, "port": 587, "timeout": 30.0})
    assert msg["Bcc"] is None
    assert "c@d.example" not in str(msg["To"])
    assert "\n" not in str(msg["From"])


# ---------------------------------------------------- composed rehearsal
def test_composed_forged_inputs_honest_outputs(tmp_path):
    # Forged duplicate closes + respelled mention + secret
    # label compose into unknown/breakeven-honest surfaces,
    # while the honest inputs render unchanged.
    text = build_daily_summary(
        day=DAY, halted=False,
        records=[_close(alert_id="A1", pnl_money=0.004,
                        r_net=0.004),
                 _close(alert_id="ａ１", pnl_money=0.004,
                        r_net=0.004)])
    assert "Trades closed: 1" in text
    assert "🟢" not in text and "Net: +0.00" not in text
    out = narrate({"direction": 1, "score": 70, "targets": [],
                   "factors": [
                       ("exam\u200bple: trend-aligned "
                        "continuation (up)")]})
    assert "Trend-aligned" not in out
    honest = build_daily_summary(day=DAY, halted=False,
                                 records=[_close()])
    assert "Net: +100.00" in honest
    assert "Win rate today: 100%" in honest
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="Desk card for the day.",
        stats={"trades": 1, "wins": 1, "losses": 0,
               "win_rate": 100.0, "pnl": 100.0})
    assert family["stats"]["win_rate"] == 100.0
    assert family["stats"]["pnl"] == 100.0
