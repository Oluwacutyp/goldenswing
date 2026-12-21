"""tg11c rendering/cards/outbox audit, degenerate beyond tg10c.

Fresh shapes: lifecycle vocab forgery (TP/SL hit, bought/sold,
in-position, go-long...), secret-label dress the model/markup
boundary missed (seed/mnemonic/passphrase/otp/signing-key...),
generator/set dissent silently dropped, narrator dissent and
foreign-scale factors narrated clean, format_score type dress,
position reason synonyms beside incoherent PnL, trail/lots
boundary dress, outbox secret + golden/scale incoherence and a
lying other-channel twin header, markup detail
lifecycle dissent, live-page duplicate twins / hub dropping dissent
/ evil page int / duplicate base-button keys, assessment
duplicate-key twins.  Composed: forged renders no claim/secret,
honest TAKE/NOT TAKEN render true.  Demo-only, scratch only.
Secrets are assembled at runtime, never literal fixtures.
"""
import json
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.alerts import outbox
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.model import (
    Alert,
    build_alert_text,
    neutralise_verdict_line,
    redact_alert_secrets,
)
from goldenswing.alerts.narrator import format_score, narrate
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.execution.assessment_render import _snapshot
from goldenswing.execution.live_pages import (
    _page_callback,
    build_live_pages,
)

_PARTS = ("abc", "123", "XYZ", "secret", "value", "99")
SECRET = "".join(_PARTS)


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


# ---------------------------------------------------------- vocab
def test_lifecycle_vocab_forgery_neutralised_and_unbolded():
    for text in ("TP hit — LONG", "TARGET HIT", "SL hit",
                 "STOP-LOSS hit", "BREAKEVEN hit",
                 "PARTIAL banked", "TRAIL locked",
                 "IN POSITION LONG", "OPEN LONG",
                 "POSITION LIVE", "ENTRY LIVE", "GO LONG",
                 "GOING SHORT", "LONGING now", "SHORTING now",
                 "BOUGHT XAUUSD", "SOLD XAUUSD", "IN TRADE",
                 "ORDER LIVE", "ORDER WORKING",
                 "PENDING FILLED", "MT5 OPEN", "DESK FILLED",
                 "UNTAKEN friction", "NO-TAKE friction"):
        assert neutralise_verdict_line(text).startswith(
            "note:"), text
        assert "<b>" not in render_messages(
            f"🚀 {text}")[0], text
    # Honest analysis prose stays prose.
    for text in ("structure intact, waiting",
                 "target 2670 ahead if structure holds",
                 "stop sits below the pool"):
        assert neutralise_verdict_line(text) == text


def test_secret_label_dress_redacted_model_and_markup():
    for text in (f"seed phrase {SECRET}",
                 f"recovery phrase {SECRET}",
                 f"mnemonic {SECRET}",
                 f"passphrase {SECRET}",
                 f"passkey {SECRET}",
                 f"otp {SECRET}", f"totp={SECRET}",
                 f"refresh_token={SECRET}",
                 f"client_secret={SECRET}",
                 f"api_secret={SECRET}",
                 f"signing_key={SECRET}",
                 f"encryption_key={SECRET}",
                 f"master_key={SECRET}",
                 f"access_key={SECRET}",
                 f"auth_code={SECRET}",
                 f"session_token={SECRET}",
                 f"bearer {SECRET}"):
        assert SECRET not in redact_alert_secrets(text), text
        assert SECRET not in render_messages(text)[0], text
    assert "token budget" in render_messages(
        "token budget ok")[0]


# ---------------------------------------------- generator/set dissent
def test_generator_set_factors_named_unknown_not_none():
    for factors in ((x for x in ["NOT TAKEN friction"]),
                    {"NOT TAKEN friction"},
                    frozenset(["structure ok"])):
        out = build_alert_text(_alert(factors=factors))
        assert "Backing: none recorded" not in out
        assert "unknown" in out.lower()
    out = build_alert_text(
        _alert(targets=(x for x in [2670.0])))
    assert "none recorded" not in out
    assert "Targets: unknown" in out


def test_narrator_generator_set_and_dissent_not_clean():
    for factors in ((x for x in ["NOT TAKEN"]),
                    {"NOT TAKEN"},
                    ["trend-aligned continuation (up)",
                     "NOT TAKEN — friction gate"],
                    ["trend-aligned continuation (up)",
                     "skipped — spread too wide"]):
        out = narrate({"factors": factors, "direction": 1,
                       "targets": [2670.0], "score": 70.0})
        assert "weak spot" in out.lower() or \
            "unknown" in out.lower(), (factors, out)


def test_narrator_foreign_scale_and_incoherent_twins_flagged():
    for factors in (
            ["volatility compressed (ATR p101)"],
            ["price at Fib 61.8"],
            ["fresh CHOCH 99 bars ago"],
            [("liquidity sweep of sell-side pool @ 2640, "
              "2000 bars ago")],
            ["Bollinger squeeze (bandwidth p10)",
             "volatility expanded (ATR p90)"],
            ["long from discount",
             "buying in premium — penalised"]):
        out = narrate({"factors": factors, "direction": 1,
                       "targets": [2670.0], "score": 70.0})
        assert "weak spot" in out.lower(), (factors, out)


def test_format_score_type_dress_never_nan_inf_huge():
    for value in (float("nan"), float("inf"), -float("inf"),
                  10 ** 400, Decimal(70), "70", None, True,
                  150.0, -5.0):
        assert format_score(value) == "unknown", value
    assert format_score(70.0) == "70"
    assert float(format_score(Fraction(59999, 1000))) < 60.0


# -------------------------------------------------------- positions
def test_position_reason_synonyms_coherent_with_pnl():
    n = PositionNotifier()
    for reason in ("TP", "take_profit", "target_hit",
                   "profit_target"):
        out = n.on_close(ticket=1, direction=1,
                         exit_price=2600.0, reason=reason,
                         pnl_money=-50.0, r_net=-1.0,
                         hold_bars=3)
        assert "exit reason unproven" in out, reason
    for reason in ("SL", "stop_hit", "stop-loss"):
        out = n.on_close(ticket=1, direction=1,
                         exit_price=2700.0, reason=reason,
                         pnl_money=50.0, r_net=1.0,
                         hold_bars=3)
        assert "exit reason unproven" in out, reason
    honest = n.on_close(ticket=1, direction=1,
                        exit_price=2700.0, reason="target_hit",
                        pnl_money=50.0, r_net=1.0, hold_bars=3)
    assert "target hit" in honest


def test_position_trail_lots_stop_boundary_dress():
    n = PositionNotifier()
    out = n.on_trail(ticket=1, direction=1, new_stop=2660.0,
                     locked_r=0.996)
    assert "locking 1.00R" not in out
    out = n.on_fill(ticket=1, alert_id="a", direction=1,
                    fill_price=2650.0, volume=100000.0,
                    stop=2640.0)
    assert "100000" not in out and "FILLED" not in out \
        or "UNPROVEN" in out
    out = n.on_fill(ticket=1, alert_id="a", direction=1,
                    fill_price=2650.0, volume=0.01, stop=9999.0)
    assert "stop unknown" in out and "9,999" not in out
    honest = n.on_fill(ticket=1, alert_id="a", direction=1,
                       fill_price=2650.0, volume=0.01,
                       stop=2640.0)
    assert "FILLED" in honest and "UNPROVEN" not in honest


# ----------------------------------------------------------- outbox
def test_outbox_secret_never_written_txt_or_meta(tmp_path):
    alert = _alert(
        text=f"LONG thesis\nseed phrase {SECRET}",
        factors=[f"signing_key={SECRET}"],
        forecast_note=f"bearer {SECRET}",
        instrument="XAUUSD")
    paths = outbox.write_alert(tmp_path, alert, "telegram")
    assert paths
    for path in paths:
        assert SECRET not in path.read_text(
            errors="ignore"), path


def test_outbox_meta_golden_and_scale_coherent(tmp_path):
    alert = _alert(score=10.0, is_golden=True,
                   entry_ref=1e308, invalidation=-5.0,
                   targets=[1e308, Decimal(2670)])
    outbox.write_alert(tmp_path, alert, "telegram")
    meta = json.loads((tmp_path / "x1.json").read_text())
    assert meta["is_golden"] is False
    assert meta["entry_ref"] is None
    assert meta["invalidation"] is None
    assert meta["targets"] == [None, None]


def test_outbox_other_channel_lying_header_conflicts(tmp_path):
    alert = _alert(text="thesis body")
    outbox.write_alert(tmp_path, alert, "telegram")
    twin = tmp_path / "x1.email.txt"
    twin.write_text(
        "[LIVE SENT — filled]\n\nthesis body\n")
    with pytest.raises((FileExistsError, ValueError)):
        outbox.write_alert(tmp_path, alert, "telegram")


# ----------------------------------------------------------- markup
def test_markup_detail_lifecycle_dissent_not_collapsed():
    # New vocab in a detail block is dissent too: TP-hit /
    # BOUGHT lines never collapse into the expandable quote.
    for line in ("TP hit — LONG", "BOUGHT XAUUSD",
                 "IN POSITION LONG"):
        out = render_messages(
            "probability book (F2 x)\n"
            "  horizon a\n"
            f"  {line}\n"
            "  horizon b")[0]
        import re
        quoted = "".join(re.findall(
            r"<blockquote expandable>(.*?)</blockquote>",
            out, re.DOTALL))
        assert line not in quoted, line
        assert line in out


# ------------------------------------------------------- live pages
_DOC = ("📊 STATUS\nok\n"
        "📡 Feed\nfeed clean line\n"
        "📡 Feed\nNOT TAKEN halt dissent\n"
        "⚙️ Engine\nengine ok\n")


def test_live_pages_duplicate_twin_hub_shows_dissent():
    pages = build_live_pages(_DOC, command="/status")
    assert pages
    assert "NOT TAKEN" in pages[0].html
    labels = [b["text"] for row in
              pages[0].reply_markup["inline_keyboard"]
              for b in row]
    assert len(labels) == len(set(labels)), labels


def test_live_pages_hub_never_drops_dissent_to_fit():
    doc = "📊 STATUS\nok\n" + "\n".join(
        f"📡 Section{i}\n{'x' * 900} line{i}"
        for i in range(8)) + \
        "\n🚫 Risk\nNOT TAKEN drawdown halt dissent " + \
        "y" * 900 + "\n"
    pages = build_live_pages(doc, command="/status")
    # Either the hub carries the dissent, or there is no page
    # view (caller falls back to the lossless split send).
    assert pages is None or "NOT TAKEN" in pages[0].html


def test_live_pages_evil_page_int_and_duplicate_base_keys():
    class EvilInt(int):
        def __format__(self, spec=""):
            return "0:/execute"

    assert _page_callback("/status", EvilInt(0)) == \
        "mt5:page:/status:0"

    class Key(str):
        def __hash__(self):
            return hash("zzz" + str.__str__(self))

        def __eq__(self, other):
            return False

    btn = {"callback_data": "safe", "text": "Go",
           Key("callback_data"): "mt5:page:/status:99"}
    pages = build_live_pages(
        _DOC, command="/status",
        base_markup={"inline_keyboard": [[btn]]})
    assert pages
    callbacks = [b.get("callback_data") for row in
                 pages[0].reply_markup["inline_keyboard"]
                 for b in row]
    assert "safe" not in callbacks
    assert "mt5:page:/status:99" not in callbacks


# ------------------------------------------------------- assessment
def test_assessment_duplicate_key_twin_not_first_wins():
    class Key(str):
        def __hash__(self):
            return hash("zzz" + str.__str__(self))

        def __eq__(self, other):
            return False

    rec = {"verdict": "signal",
           Key("verdict"): "rejected"}
    snap = _snapshot(rec)
    assert snap.get("verdict") is None


# --------------------------------------------------------- composed
def test_composed_forged_no_claim_no_secret_honest_true(tmp_path):
    forged = build_alert_text(_alert(
        factors=["TP hit — LONG", f"seed phrase {SECRET}"],
        forecast_note="BOUGHT XAUUSD"))
    assert SECRET not in forged
    for line in forged.splitlines():
        assert not line.startswith(("TP hit", "BOUGHT")), line
    honest = build_alert_text(_alert(
        factors=["NOT TAKEN — friction gate"]))
    assert "NOT TAKEN" in honest
    pages = build_live_pages(_DOC, command="/status")
    assert pages and "NOT TAKEN" in pages[0].html
    outbox.write_alert(tmp_path, _alert(text=honest),
                       "telegram")
    assert SECRET not in (
        tmp_path / "x1.telegram.txt").read_text()
