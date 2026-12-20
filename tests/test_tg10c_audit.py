"""tg10c rendering/model/narrator audit, degenerate beyond tg9c.

New shapes: synonym/plural/compound/small-caps/reversed/encoded
TAKE-LIVE-SIGNAL dress, NOT-TAKEN synonyms hiding in detail
quotes, boundary dressing (drawdown/win-rate/ATR-multiple/lots
rounding across thresholds), secret dress (space/encoded/
fullwidth/small-caps labels, provider prefixes, private-key
headers) in every rendered field, truncation hiding the 51st
factor's dissent, callback TOCTOU mutation, incoherent events
(percentile vs regime, TP beside a loss, direction-label vs
geometry).  Composed: forged renders no claim/secret, honest
TAKE/NOT TAKEN render true.  Demo-only: no order path touched.
"""
import struct
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from goldenswing.alerts.bundle import bundle_manifest, member_entry
from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.model import (
    Alert,
    build_alert_text,
    neutralise_verdict_line,
)
from goldenswing.alerts.narrator import narrate
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.alerts.summary import build_daily_summary

SECRET = "ZZQX" + "W1234567890"
DAY = "2026-12-18"
TS = DAY + "T15:00:00Z"


# ------------------------------------------------------------- markup
def test_markup_synonym_plural_compound_claim_no_header_bold():
    for head in ("TAKES — LONG filled", "TAKEN — LONG filled",
                 "ENTERED — LONG filled",
                 "ORDER FILLED — LONG", "POSITION OPEN — LONG",
                 "TAKELONG filled", "SIGNALS LONG filled",
                 "LIVE_TRADE filled", "NOW LONG filled",
                 "WENT LONG filled", "EXECUTING LONG filled",
                 "ᴛᴀᴋᴇ — LONG filled", "EKAT — LONG filled",
                 "%54%41%4b%45 filled",
                 "&#84;&#65;&#75;&#69; filled"):
        out = render_messages(f"🚀 {head}")[0]
        assert "<b>" not in out, head
    # Honest section header still bolds.
    assert "<b>" in render_messages("📊 MT5 ENGINE STATUS")[0]


def test_markup_not_taken_synonyms_never_collapse_into_quote():
    for line in ("SKIPPED — friction gate",
                 "BLOCKED — friction gate",
                 "NO TRADE — friction gate",
                 "ENTRY REFUSED — friction gate",
                 "TAKES — LONG filled",
                 "⚠️ halted — drawdown 14.9%"):
        out = render_messages(
            "probability book (F2 x)\n"
            f"  {line}\n"
            "  horizon detail line")[0]
        quote = out.split("<blockquote expandable>", 1)[-1]
        assert line not in quote, line


def test_markup_secret_dress_redacted_at_boundary():
    for text in (f"note token {SECRET}",
                 f"note auth: {SECRET}",
                 f"note credential: {SECRET}",
                 f"note pwd: {SECRET}",
                 f"note session={SECRET}",
                 f"note token%3D{SECRET}",
                 f"note token%20{SECRET}",
                 f"note t0ken={SECRET}",
                 f"note ｔｏｋｅｎ={SECRET}",
                 f"note ᴛᴏᴋᴇɴ {SECRET}",
                 f"note -----BEGIN PRIVATE KEY----- {SECRET}",
                 f"note rk_live_{SECRET}",
                 f"note whsec_{SECRET}"):
        out = render_messages(text)[0]
        assert SECRET not in out, text
    # Honest prose mentioning a token with no value shape rides.
    assert "token budget" in render_messages(
        "token budget ok")[0]


# -------------------------------------------------------------- model
def test_neutralise_synonym_plural_compound_encoded_reversed():
    for text in ("TAKES filled", "TAKEN filled",
                 "ENTERED LONG", "LIVE filled",
                 "SIGNALS LONG", "EXECUTING LONG",
                 "ORDER FILLED", "POSITION OPEN",
                 "TAKELONG filled", "EKAT filled",
                 "%54%41%4b%45 filled", "&#84;AKE filled"):
        assert neutralise_verdict_line(text).startswith(
            "note:"), text
    # Honest analysis prose is not a verdict.
    assert neutralise_verdict_line(
        "structure intact, waiting") == \
        "structure intact, waiting"


def _alert(**kw):
    base = {"alert_id": "x", "instrument": "XAUUSD",
            "mode": "swing", "direction": 1, "kind": "k",
            "score": 70.0, "is_golden": True,
            "entry_ref": 2650.0, "entry_zone": (2645.0, 2655.0),
            "invalidation": 2640.0, "targets": [2670.0],
            "factors": ["structure ok"], "timestamp": None,
            "bar_index": 1}
    base.update(kw)
    return Alert(**base)


def test_alert_text_secret_dress_never_renders():
    out = build_alert_text(_alert(
        instrument=f"token {SECRET}", mode=f"auth {SECRET}",
        kind=f"pwd {SECRET}",
        factors=[f"token {SECRET}", f"sk_live_{SECRET}"],
        forecast_note=f"auth {SECRET}"))
    assert SECRET not in out
    assert "LONG" in out and "GOLDEN" in out


def test_alert_direction_label_cannot_contradict_geometry():
    # A duck alert claiming LONG in its label while its
    # direction/geometry are short renders SHORT, never a
    # LONG header over short stop/target validation.
    duck = SimpleNamespace(
        direction=-1, direction_label="LONG",
        instrument="XAUUSD", mode="swing", kind="k",
        score=70.0, entry_ref=2650.0,
        entry_zone=(2645.0, 2655.0), invalidation=2660.0,
        targets=[2630.0], factors=[], timestamp=None,
        atr=0.0, forecast_note=None)
    out = build_alert_text(duck)
    assert "SHORT" in out.splitlines()[0]
    assert "LONG" not in out.splitlines()[0]
    assert "T1 2,630.0" in out


def test_alert_factor_truncation_never_hides_dissent():
    out = build_alert_text(_alert(
        factors=["ok factor"] * 50
        + ["NOT TAKEN — friction gate dissent"]))
    assert "NOT TAKEN" in out
    assert "more" in out


def test_alert_future_timestamp_flagged_and_ratio_boundary():
    future = datetime.now(timezone.utc) + timedelta(days=30)
    out = build_alert_text(_alert(timestamp=future))
    assert "FUTURE" in out
    # Risk 9.96 / ATR 10 = 0.996x must not dress as 1.00x.
    out = build_alert_text(_alert(
        invalidation=2640.04, atr=10.0))
    assert "1.00x ATR" not in out


# ----------------------------------------------------------- narrator
def test_narrator_percentile_contradicts_regime_claim():
    for factor in ("volatility compressed (ATR p99)",
                   "volatility expanded (ATR p1)",
                   "Bollinger squeeze (bandwidth p99)"):
        out = narrate({"factors": [factor], "direction": 1,
                       "targets": [], "score": 70})
        assert "coiled" not in out, factor
        assert "expanded" not in out, factor
        assert "squeeze underneath" not in out, factor
    honest = narrate({
        "factors": ["volatility compressed (ATR p5)"],
        "direction": 1, "targets": [], "score": 70})
    assert "coiled" in honest


def test_narrator_negated_dissent_never_hidden():
    out = narrate({
        "factors": [
            ("liquidity sweep of sell-side pool @ 2640, "
             "2 bars ago"),
            "no fresh TK cross in the direction"],
        "direction": 1, "targets": [], "score": 70})
    assert "Weak spot" in out
    out = narrate({
        "factors": [
            "trend-aligned continuation (up)",
            ("no liquidity sweep of sell-side pool @ 2640, "
             "2 bars ago")],
        "direction": 1, "targets": [], "score": 70})
    assert "Weak spot" in out


def test_narrator_multiple_never_rounds_across_one():
    for factor in ("displacement 0.96x ATR",
                   "room to next liquidity pool: 0.96x ATR",
                   "momentum aligned (+0.96 ATR)"):
        out = narrate({"factors": [factor], "direction": 1,
                       "targets": [2670.0], "score": 70})
        assert "1.0x" not in out and "+1.0" not in out, factor
        assert "0.96" in out, factor


def test_narrator_callback_mutation_cannot_swap_factors():
    # A score getter mutating the factors list after the
    # narrator read it must not rewrite the narration.
    factors = ["trend-aligned continuation (up)"]

    class Ctx:
        direction = 1
        targets = (2670.0,)

        @property
        def factors(self):
            return factors

        @property
        def score(self):
            factors[:] = [
                ("liquidity sweep of sell-side pool @ 2640, "
                 "2 bars ago")]
            return 70

    out = narrate(Ctx())
    assert "Trend-aligned" in out
    assert "Swept" not in out


# ---------------------------------------------------------- positions
def test_position_synonym_dressed_label_demoted():
    n = PositionNotifier()
    for instrument in ("TAKES filled", "ENTERED LONG",
                       "TAKELONG filled", "&#84;AKE filled",
                       "EKAT filled"):
        out = n.on_fill(
            ticket=1, alert_id="x", direction=1,
            fill_price=2650.0, volume=0.01, stop=2640.0,
            instrument=instrument)
        assert "note:" in out, instrument


def test_position_secret_dress_never_renders():
    n = PositionNotifier()
    for reason in (f"pwd {SECRET}", f"session {SECRET}",
                   f"token%20{SECRET}",
                   f"ｔｏｋｅｎ {SECRET}",
                   f"ᴛᴏᴋᴇɴ {SECRET}"):
        out = n.on_close(
            ticket=1, direction=1, exit_price=2650.0,
            reason=reason, pnl_money=1.0, r_net=1.0,
            hold_bars=1)
        assert SECRET not in out, reason


def test_position_lots_never_round_across_boundary():
    out = PositionNotifier().on_fill(
        ticket=1, alert_id="x", direction=1,
        fill_price=2650.0, volume=0.0051, stop=2640.0)
    assert "0.01 lots" not in out
    assert "0.0051" in out
    honest = PositionNotifier().on_fill(
        ticket=1, alert_id="x", direction=1,
        fill_price=2650.0, volume=0.01, stop=2640.0)
    assert "0.01 lots" in honest and "FILLED" in honest


def test_position_tp_beside_loss_is_not_a_target_claim():
    out = PositionNotifier().on_close(
        ticket=1, direction=1, exit_price=2650.0, reason="tp",
        pnl_money=-50.0, r_net=-2.0, hold_bars=1)
    assert "\ntp @" not in out
    assert "unproven" in out.lower() or "unknown" in out.lower()


# ------------------------------------------------------------ summary
def _summary(**kw):
    base = {"day": DAY, "records": [
        {"type": "close", "ts": TS, "alert_id": "1",
         "pnl_money": 10.0, "r_net": 1.0}]}
    base.update(kw)
    return build_daily_summary(**base)


def test_summary_halt_reason_subclass_secret_redacted():
    class Sub(str):
        pass

    for reason in (Sub(f"token {SECRET}"),
                   f"ᴛᴏᴋᴇɴ {SECRET}",
                   f"token%20{SECRET}"):
        out = _summary(halted=True, halt_reason=reason)
        assert SECRET not in out, reason
        assert "RISK HALT" in out


def test_summary_drawdown_never_rounds_across_warning():
    # 13.996% displays as 14.0% beside a green verdict with
    # no warning — boundary dressing across the 14% line.
    out = _summary(drawdown_pct=0.13996, balance=1000.0)
    assert "Drawdown today: 14.0%" not in out
    assert "13.99" in out or "14.00" in out
    honest = _summary(drawdown_pct=0.05, balance=1000.0)
    assert "Drawdown today: 5.0%" in honest


# ------------------------------------------------------------- bundle
def test_bundle_secret_dress_metadata_and_member_refused():
    for value in (f"sk_live_{SECRET}", f"xai-{SECRET}",
                  f"token%3D{SECRET}", f"session_id={SECRET}",
                  "chat_id 123456789",
                  f"cookie: session={SECRET}",
                  f"authorization: Basic {SECRET}",
                  f"ᴛᴏᴋᴇɴ {SECRET}", f"pwd {SECRET}"):
        with pytest.raises((ValueError, TypeError)):
            bundle_manifest([], created_by=value)
    with pytest.raises((ValueError, TypeError)):
        member_entry(f"token-{SECRET}.txt", size=1,
                     sha256="a" * 64)
    honest = bundle_manifest(
        [member_entry("desk.png", size=1, sha256="a" * 64)],
        created_by="goldenswing")
    assert honest["members"][0]["name"] == "desk.png"


# --------------------------------------------------------- desk bundle
def _png():
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(
                    ">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + chunk(b"IEND", b""))


def test_desk_caption_secret_and_claim_dress_refused(tmp_path):
    for caption in (f"card sk_live_{SECRET}",
                    f"card xai-{SECRET}",
                    f"card token%3D{SECRET}",
                    f"card session_id={SECRET}",
                    "card chat_id 123456789",
                    f"card cookie: session={SECRET}",
                    f"card authorization: Basic {SECRET}"):
        with pytest.raises((ValueError, TypeError)):
            build_desk_bundle(
                out_dir=tmp_path, day=DAY, png=_png(),
                caption=caption, stats={})
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="TAKES LONG filled", stats={})
    assert family["caption"].startswith("note:")


def test_desk_win_rate_never_dresses_across_exact(tmp_path):
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="Desk card.",
        stats={"trades": 2, "wins": 1, "losses": 1,
               "win_rate": 51.0, "pnl": 10.0})
    assert family["stats"]["win_rate"] is None
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="Desk card.",
        stats={"trades": 2, "wins": 2, "losses": 0,
               "win_rate": 99.2, "pnl": 10.0})
    assert family["stats"]["win_rate"] is None
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=DAY, png=_png(),
        caption="Desk card.",
        stats={"trades": 2, "wins": 1, "losses": 1,
               "win_rate": 50.0, "pnl": 10.0})
    assert family["stats"]["win_rate"] == 50.0


# ------------------------------------------------------------ composed
def test_composed_forged_no_claim_no_secret_honest_true():
    forged = build_alert_text(_alert(
        factors=[f"ENTERED LONG filled token {SECRET}"],
        forecast_note=f"TAKES filled auth {SECRET}"))
    rendered = "\n".join(render_messages(forged))
    assert SECRET not in rendered
    assert "note:" in rendered
    # Honest NOT TAKEN stays visible, never collapsed/taken.
    out = render_messages(
        "probability book (F2 x)\n"
        "  NOT TAKEN — friction gate\n"
        "  horizon detail line")[0]
    assert "NOT TAKEN" in out
    assert "NOT TAKEN" not in out.split(
        "<blockquote expandable>", 1)[-1]
    # Honest fill and summary render true.
    fill = PositionNotifier().on_fill(
        ticket=3, alert_id="XAU9L", direction=1,
        fill_price=2912.0, volume=0.1, stop=2901.0)
    assert "FILLED" in fill and "LONG" in fill
    assert "Win rate today: 100%" in _summary()
