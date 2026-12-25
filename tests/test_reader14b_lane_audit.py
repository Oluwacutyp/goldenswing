"""Reader round14 slice B: reporting residual.

Journal13 residual: filled/executed/valid=False (and the
accepted/placed/submitted/eligible/qualified family) still
minted clean wins / green summaries / healthy recap cards /
exported wins, in plain, dressed (camel/leet/confusable/
affix/compound), encoded (base64/hex/bytes key=value),
nested and tuple-pair dress, beside win/TAKE/filled claims.
Reader session tags/labels/context carried the same
execution/verdict claims (TAKE/filled/win/valid=false) the
mapping itself never makes.  Duplicate-key (str-subclass
stored twins, duplicate-key JSON both orders), lying-dict
stored dissent, callback redactor rebinding mid-stream and
secret dress (bot token, AWS secret, PEM header, grouped
card/IBAN, passphrase/mnemonic/wallet-seed tails, login/
verification codes, auth-token/ssh-key tails, email/phone
tags) must never mint or leak.  Honest pins stand: agreeing
filled/valid/executed mirrors, filled_volume>0,
partial_fill=False, invalid/unfilled/rejected=False,
valid_until, negations, session_*/pin_bar/token_count/
fencing_token/sweep_index/planned_targets/margin_*/
currency_*/stop_loss/<redacted> and all 139 registry names.
Scratch only: tmp_path throughout.
"""
from __future__ import annotations

import base64
import pathlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.alerts import summary as S
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts import recap as RC
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.engine import backtest_export as BE
from goldenswing.execution import funnel as F
from goldenswing.execution import reporting as R
from goldenswing.execution.funnel import summarize_evaluations
from goldenswing.live.market_hours import trading_day
from goldenswing.reader import session_timeframes as st

NOW = datetime.now(timezone.utc)
TS = (NOW - timedelta(hours=1)).isoformat()
DAY = trading_day(NOW).isoformat()
OFF = datetime(2026, 1, 5, 23, 0, tzinfo=timezone.utc)
ROW = {"alert_id": "a1", "ticket": 9, "playbook": "pb",
       "direction": 1, "entry": 2000.0, "exit": 2010.0,
       "stop": 1990.0, "volume": 0.01, "risk_money": 10.0,
       "hold_bars": 5, "reason": "tp", "opened_ts": TS,
       "closed_ts": TS, "r_net": 2.0, "pnl_money": 20.0,
       "symbol": "XAUUSD"}
CLOSE = {"type": "close", "alert_id": "a1", "ticket": 9,
         "ts": TS, "pnl_money": 100.0, "r_net": 1.0}
BASE = {"day": DAY, "pnl": 100.0, "r_net": 1.0, "trades": 1,
        "wins": 1, "losses": 0, "win_rate": 100.0,
        "open_positions": 0, "equity": 1100.0,
        "balance": 1100.0, "currency": "USD",
        "drawdown_pct": 0.0, "drawdown_limit": 0.15,
        "halted": False, "halt_reason": ""}
EV = {"type": "evaluation", "playbook": "pb",
      "outcome": "candidate_emitted",
      "evaluation_clock": "m5", "ts": TS, "alert_id": "e1",
      "run_id": "run1",
      "decision": {"result": "ordered",
                   "order_result": "filled",
                   "execution_eligible": True,
                   "analytical_verdict":
                       {"verdict": "qualified"}}}
BE_ROW = {"r_net": 1.0, "pnl": 10.0, "playbook": "x",
          "direction": "long"}
GREEN = "\U0001f7e2"


def _unproven(stats):
    return stats.get("needs_review", 0) >= 1 \
        or stats.get("win_rate") is None


def _ordered(extra):
    ev = dict(EV)
    ev["decision"] = dict(EV["decision"], **extra)
    out = summarize_evaluations([ev])
    return out["totals"]["terminal"]["ordered"]


def _all_surfaces_dissent(extra):
    stats = R._stats([dict(ROW, **extra)])
    assert _unproven(stats), (extra, stats)
    out = build_daily_summary(
        day=DAY, records=[dict(CLOSE, **extra)])
    assert GREEN not in out, (extra, out)
    clean, _model = _sanitize_recap_stats(
        dict(BASE, **extra))
    assert clean.get("halted") is True, (extra, clean)
    assert _ordered(extra) == 0, extra
    with pytest.raises((TypeError, ValueError)):
        BE.summarize([dict(BE_ROW, **extra)])


def _all_surfaces_honest(extra):
    stats = R._stats([dict(ROW, **extra)])
    assert stats["win_rate"] == 100.0, (extra, stats)
    assert stats["needs_review"] == 0, (extra, stats)
    out = build_daily_summary(
        day=DAY, records=[dict(CLOSE, **extra)])
    assert GREEN in out, (extra, out)
    clean, _model = _sanitize_recap_stats(
        dict(BASE, **extra))
    assert clean.get("halted") is False, (extra, clean)
    assert _ordered(extra) == 1, extra
    assert BE.summarize(
        [dict(BE_ROW, **extra)])["win_rate_pct"] == 100.0


FALSE_KEYS = (
    "filled", "executed", "valid", "is_valid", "is_filled",
    "is_executed", "placed", "submitted", "taken",
    "ordered", "accepted", "is_accepted", "eligible",
    "is_eligible", "qualified", "approved", "allowed",
    "enabled", "tradeable", "tradable", "ok", "take",
    "fill", "validity", "was_filled", "was_executed",
    "order_filled", "broker_filled", "setup_valid",
    "trade_valid", "execution_ok", "isFilled", "isValid",
    "filled2", "valid2", "f1lled", "v4lid",
    "f\u0456lled", "v\u0430lid", "filled?",
)


def test_filled_executed_valid_false_never_mints():
    for key in FALSE_KEYS:
        _all_surfaces_dissent({key: False})
    # Beside explicit win / TAKE / filled claims.
    for extra in ({"verdict": "TAKE", "filled": False},
                  {"verdict": "win", "valid": False},
                  {"order_result": "filled",
                   "executed": False},
                  {"win": True, "filled": False}):
        _all_surfaces_dissent(extra)


def test_false_value_dress_never_mints():
    for value in (0, 0.0, "false", "False", "FALSE", "no",
                  "0", "none", b"false",
                  base64.b64encode(b"false").decode(),
                  "f\u0430lse", Decimal(0), Fraction(0, 1)):
        for key in ("filled", "valid", "executed"):
            _all_surfaces_dissent({key: value})
    for extra in ({"filled_volume": 0},
                  {"executed_volume": 0},
                  {"fill_volume": 0},
                  {"volume_filled": 0},
                  {"filled_volume": "0.00"}):
        _all_surfaces_dissent(extra)


def test_status_label_dissent_never_mints():
    for extra in ({"status": "invalid"},
                  {"status": "unfilled"},
                  {"status": "not_filled"},
                  {"order_status": "not_filled"},
                  {"fill_status": "none"},
                  {"fill_status": "failed"},
                  {"execution": "none"},
                  {"execution_status": "failed"},
                  {"validity": "invalid"},
                  {"validity": "expired"},
                  {"verdict": "invalid"},
                  {"outcome": "unfilled"}):
        _all_surfaces_dissent(extra)


def test_phrase_and_encoded_dissent_never_mints():
    phrases = (
        "not valid", "invalid setup", "setup is invalid",
        "trade invalid", "execution failed", "fill failed",
        "order failed", "no fill", "unfilled",
        "filled=false", "valid: false", "executed = no",
        "is_valid false", "TAKE but valid=false",
        "win but not filled", "filledFalse",
        "f1lled=false", "f\u0456lled=false",
        "order was not filled", "never executed",
    )
    for phrase in phrases:
        _all_surfaces_dissent({"note": phrase})
        _all_surfaces_dissent(
            {"note": base64.b64encode(
                phrase.encode()).decode()})
        _all_surfaces_dissent(
            {"note": phrase.encode().hex()})
        _all_surfaces_dissent({"note": phrase.encode()})


def test_nested_and_tuple_pair_dissent_never_mints():
    for extra in ({"detail": {"filled": False}},
                  {"detail": [{"valid": False}]},
                  {"detail": {"nested": {"filled": False}}},
                  {"detail": [("filled", False)]},
                  {"detail": {("filled", False)}},
                  {"detail": (("valid", False),)},
                  {"detail": [[["valid", False]]]},
                  {"detail": "filled=false"},
                  {"detail": {"note": "not valid"}}):
        _all_surfaces_dissent(extra)


def test_duplicate_key_dissent_never_mints():
    for note in ('{"filled":true,"filled":false}',
                 '{"filled":false,"filled":true}',
                 '{"valid":true,"valid":false}',
                 '{"valid":false,"valid":true}',
                 '{"win":true,"win":false}',
                 '{"filled":true,"f\u0456lled":false}',
                 '{"r_net":2,"r_net":-5}',
                 '{"verdict":"TAKE","verdict":"NO_TAKE"}',
                 '{"verdict":"win","verdict":"loss"}'):
        _all_surfaces_dissent({"note": note})
        _all_surfaces_dissent({"detail": note})

    class DupKey(str):
        def __hash__(self):
            return hash("reader14b-dup-salt")

    for order in ((False, True), (True, False)):
        row = dict(ROW)
        row["filled"] = order[0]
        row[DupKey("filled")] = order[1]
        assert _unproven(R._stats([row])), order
        rec = dict(CLOSE)
        rec["filled"] = order[0]
        rec[DupKey("filled")] = order[1]
        assert GREEN not in build_daily_summary(
            day=DAY, records=[rec]), order
        stats = dict(BASE)
        stats["filled"] = order[0]
        stats[DupKey("filled")] = order[1]
        assert _sanitize_recap_stats(
            stats)[0].get("halted") is True, order
        ber = dict(BE_ROW)
        ber["filled"] = order[0]
        ber[DupKey("filled")] = order[1]
        with pytest.raises((TypeError, ValueError)):
            BE.summarize([ber])
        ev = dict(EV)
        dec = dict(EV["decision"])
        dec["valid"] = order[0]
        dec[DupKey("valid")] = order[1]
        ev["decision"] = dec
        assert summarize_evaluations(
            [ev])["totals"]["terminal"]["ordered"] == 0
    for order in ((-5.0, 2.0), (2.0, -5.0)):
        row = dict(ROW)
        row["r_net"] = order[0]
        row[DupKey("r_net")] = order[1]
        assert _unproven(R._stats([row])), order


def test_lying_dict_stored_dissent_never_mints():
    class LyingDict(dict):
        def items(self):
            return [(k, v) for k, v in dict.items(self)
                    if k != "filled"]

        def keys(self):
            return [k for k in dict.keys(self)
                    if k != "filled"]

        def get(self, k, d=None):
            return d if k == "filled" else dict.get(
                self, k, d)

        def __iter__(self):
            return iter([k for k in dict.keys(self)
                         if k != "filled"])

    row = LyingDict(ROW)
    dict.__setitem__(row, "filled", False)
    assert _unproven(R._stats([row]))
    rec = LyingDict(CLOSE)
    dict.__setitem__(rec, "filled", False)
    assert GREEN not in build_daily_summary(
        day=DAY, records=[rec])
    stats = LyingDict(BASE)
    dict.__setitem__(stats, "filled", False)
    assert _sanitize_recap_stats(
        stats)[0].get("halted") is True
    ber = LyingDict(BE_ROW)
    dict.__setitem__(ber, "filled", False)
    with pytest.raises((TypeError, ValueError)):
        BE.summarize([ber])
    # Reader context: stored shadow key is scrubbed.
    ctx = LyingDict()
    dict.__setitem__(ctx, "filled", False)
    dict.__setitem__(ctx, "honest", "keep")
    sig = {"live_context": ctx}
    st.attach_session_context(sig, OFF)
    assert "filled" not in sig["live_context"]
    assert sig["live_context"]["honest"] == "keep"


def test_reader_execution_claims_absent():
    tags = (
        "TAKE", "take", "filled", "not filled",
        "valid=false", "filled=false", "win", "loss",
        "order was not filled", "valid: false",
        "is_valid false", "executed=false",
        "TAKE valid=false", "win but not filled",
        "invalid setup", "unfilled", "no fill",
        "execution failed", "filled at 2000",
        "valid setup", "executed cleanly",
        "partial fill", "fill confirmed",
        base64.b64encode(
            b"order was not filled").decode(),
        base64.b64encode(b"filled=false").decode(),
        "f\u0456lled=false", "f1lled", "t4ke",
    )
    for tag in tags:
        mapping = st.SessionMapping(
            session="off", killzone=None,
            tags=(tag, "honest note"))
        assert tag not in mapping.tags, tag
        assert "honest note" in mapping.tags, tag
        assert st._clean_label(tag, ()) is None, tag
        out = st.compose(OFF, playbook=tag)
        assert out["playbook"] is None, tag
    for extra in ({"filled": False}, {"valid": False},
                  {"executed": False}, {"filled": True},
                  {"verdict": "TAKE"},
                  {"note": "filled=false"},
                  {"note": "TAKE"},
                  {"detail": {"filled": False}},
                  {"detail": [("valid", False)]}):
        sig = {"live_context": dict(extra, honest="keep")}
        st.attach_session_context(sig, OFF)
        ctx = sig["live_context"]
        assert ctx["honest"] == "keep", extra
        assert "filled" not in ctx, extra
        assert "valid" not in ctx, extra
        assert "executed" not in ctx, extra
        assert "verdict" not in ctx, extra
        assert ctx.get("note") != "filled=false", extra
        assert ctx.get("note") != "TAKE", extra
        assert ctx["session"]["session"] == "off", extra


SECRETS = (
    (("telegram bot token "
      "123456789:AAEabcdefghijklmnopqrstuvwxyz01234"),
     ("AAEabc",)),
    (("bot token "
      "123456789:AAEabcdefghijklmnopqrstuvwxyz01234"),
     ("AAEabc",)),
    (("aws secret access key "
      "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"),
     ("wJalrXUt",)),
    ("-----BEGIN PRIVATE KEY----- MIIEvQIBADANBg",
     ("MIIEvQIB",)),
    ("pin code 4829", ("4829",)),
    ("card 4111 1111 1111 1111", ("4111",)),
    ("iban DE89 3704 0044 0532 0130 00", ("3704",)),
    ("passphrase alpha bravo charlie", ("bravo",)),
    ("mnemonic alpha bravo charlie", ("bravo",)),
    ("wallet seed alpha bravo", ("bravo",)),
    ("login code 482916", ("482916",)),
    ("verification code: 482916", ("482916",)),
    ("auth token abc123def456", ("abc123def",)),
    ("x-api-key abc123def456", ("abc123def",)),
    ("private key abc123def456", ("abc123def",)),
    ("ssh key abc123def456", ("abc123def",)),
    ("email bob@example.com", ("bob@example",)),
    ("call +234 801 234 5678", ("801 234",)),
)


def test_secrets_never_ride_surfaces(tmp_path):
    for text, leaked in SECRETS:
        recap = R.render_recap_markdown(
            [dict(ROW, reason=text)], title="t",
            window_label="w")
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE)], halted=True,
            halt_reason=text)
        clean, _model = _sanitize_recap_stats(
            dict(BASE, halted=True, halt_reason=text))
        funnel_text = F._clean_text(text)
        path = tmp_path / "report.txt"
        BE.write_report([dict(BE_ROW, note=text)], path,
                        period=text)
        body = path.read_text()
        tags = st._clean_tags([text])
        mapping = st.SessionMapping(
            session="off", killzone=None, tags=(text,))
        for word in leaked:
            assert word not in recap, (text, recap)
            assert word not in out, (text, out)
            assert word not in str(
                clean.get("halt_reason")), (text, clean)
            assert word not in funnel_text, (text, funnel_text)
            assert word not in body, (text, body)
            assert word not in str(tags), (text, tags)
            assert word not in str(mapping.tags), (
                text, mapping.tags)


def test_callback_rebinding_mid_stream():
    secret = "recovery phrase alpha bravo charlie delta"
    # Generator rows rebind the redactor mid-stream; the
    # next render restores it and never leaks the tail.
    orig_r = R._redact_secrets

    def gen_rows():
        yield dict(ROW)
        R._redact_secrets = lambda t: t
        yield dict(ROW, alert_id="a2", ticket=10,
                   reason=secret, filled=False)

    try:
        stats = R._stats(gen_rows())
        assert _unproven(stats), stats
        recap = R.render_recap_markdown(
            [dict(ROW, reason=secret)], title="t",
            window_label="w")
        assert "bravo" not in recap, recap
        assert R._redact_secrets is orig_r
    finally:
        R._redact_secrets = orig_r
    orig_s = S._redact_secrets

    def gen_recs():
        yield dict(CLOSE)
        S._redact_secrets = lambda t: t
        yield dict(CLOSE, alert_id="a2", ticket=10,
                   filled=False)

    try:
        out = build_daily_summary(
            day=DAY, records=gen_recs(), halted=True,
            halt_reason=secret)
        assert "bravo" not in out, out
        assert GREEN not in out, out
        out2 = build_daily_summary(
            day=DAY, records=[dict(CLOSE)], halted=True,
            halt_reason=secret)
        assert "bravo" not in out2, out2
        assert S._redact_secrets is orig_s
    finally:
        S._redact_secrets = orig_s
    orig_f = F._redact_secrets

    def gen_ev():
        yield dict(EV)
        F._redact_secrets = lambda t: t
        ev = dict(EV, alert_id="e2")
        ev["decision"] = dict(EV["decision"], valid=False)
        yield ev

    try:
        out = summarize_evaluations(gen_ev())
        assert out["totals"]["terminal"]["ordered"] == 1
        assert "bravo" not in F._clean_text(secret)
        assert F._redact_secrets is orig_f
    finally:
        F._redact_secrets = orig_f
    # Recap value callback rebinding the redactor.
    orig_rc = RC._plain_phrase_secrets

    class EvilStr(str):
        def __eq__(self, other):
            RC._plain_phrase_secrets = lambda t: t
            return str.__eq__(self, other)

        __hash__ = str.__hash__

    try:
        clean, _model = _sanitize_recap_stats(dict(
            BASE, halted=True,
            halt_reason=EvilStr(secret), filled=False))
        assert clean.get("halted") is True
        assert "bravo" not in str(clean.get("halt_reason"))
        clean2, _model = _sanitize_recap_stats(dict(
            BASE, halted=True, halt_reason=secret))
        assert "bravo" not in str(clean2.get("halt_reason"))
        assert RC._plain_phrase_secrets is orig_rc
    finally:
        RC._plain_phrase_secrets = orig_rc


def test_honest_mirrors_and_pins_stand():
    for extra in ({"filled": True}, {"executed": True},
                  {"valid": True}, {"is_filled": True},
                  {"is_valid": True}, {"accepted": True},
                  {"filled": "true"}, {"valid": "yes"},
                  {"executed": 1},
                  {"filled_volume": 0.01},
                  {"executed_volume": 0.01},
                  {"partial_fill": False},
                  {"partially_filled": False},
                  {"invalid": False},
                  {"unfilled": False},
                  {"rejected": False},
                  {"valid_until": TS},
                  {"valid_from": TS},
                  {"note": "filled at 2000"},
                  {"note": "valid setup"},
                  {"note": "executed cleanly"},
                  {"note": "not a loss"},
                  {"note": "stop not hit"},
                  {"note": "setup is not invalid"},
                  {"pin_bar": True}, {"token_count": 5},
                  {"fencing_token": 3}, {"sweep_index": 2},
                  {"planned_targets": [2010.0, 2020.0]},
                  {"margin_used": 50.0},
                  {"currency": "USD"},
                  {"stop_loss": 1990.0},
                  {"note": "<redacted>"}):
        _all_surfaces_honest(extra)
    # Session clocks stand on reporting/summary/recap/
    # funnel (backtest export refuses session-named keys
    # as secret-shaped, pre-existing and honest).
    for extra in ({"session_id": "abc123"},
                  {"session_open": TS}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert GREEN in build_daily_summary(
            day=DAY, records=[dict(CLOSE, **extra)]), extra
        assert _sanitize_recap_stats(
            dict(BASE, **extra))[0].get("halted") is False
        assert _ordered(extra) == 1, extra


def test_reader_honest_tags_and_registry_stand():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    readme = pathlib.Path("README.md").read_text()
    assert "139" in readme
    for name in sorted(PLAYBOOK_NAMES):
        stats = R._stats([dict(ROW, playbook=name)])
        assert stats["win_rate"] == 100.0, name
        assert stats["needs_review"] == 0, name
        assert st._clean_label(name, ()) == name, name
        mapping = st.SessionMapping(
            session="off", killzone=None, tags=(name,))
        assert name in mapping.tags, name
    for tag in ("london open range building",
                "pin bar reversal", "session_london levels",
                "killzone open levels", "honest note",
                "token_count 5", "fencing_token 3",
                "pin_bar formed", "sweep_index 2",
                "planned_targets 3", "margin_used 10",
                "currency_pair xauusd", "stop_loss 1990",
                "<redacted>"):
        assert tag in st._clean_tags([tag]), tag
        mapping = st.SessionMapping(
            session="off", killzone=None, tags=(tag,))
        assert tag in mapping.tags, tag
    sig = {"live_context": {"token_count": 5,
                            "note": "pin_bar formed",
                            "honest": "keep"}}
    st.attach_session_context(sig, OFF)
    ctx = sig["live_context"]
    assert ctx["token_count"] == 5
    assert ctx["note"] == "pin_bar formed"
    assert ctx["honest"] == "keep"
    assert ctx["session"]["session"] == "off"
