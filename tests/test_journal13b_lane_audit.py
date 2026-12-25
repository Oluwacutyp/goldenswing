"""Journal round13 slice B: reporting/export.

Beyond round12 (phrase/affix/container/callback-vocab):
encoded (base64/hex/camel/leet/underscored/bytes) phrase
dissent, boolean verdict synonyms (win/is_win/profitable/
green/healthy/passed/success/counted=False, verdict="L",
outcome=-1) dressed as wins, lying-list containers,
callback rebinding of the redactor/formatter functions
themselves, secret leaks in exports/recaps (email, phone
dress, ssh public-key line, 2fa code, Digest response,
session cookie, seed-words tail), backtest-export R hairs
(+1.50R from 1.4999999, -0.00R), MT5 CSV alias duplicate
headers (close_price/timestamp beside close/time), and
compact-journal confusable duplicate keys dropped as
clean bulky records.  Honest pins stand.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.alerts import summary as S
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.engine import backtest_export as BE
from goldenswing.execution import funnel as F
from goldenswing.execution import reporting as R
from goldenswing.execution.funnel import summarize_evaluations
from goldenswing.live.market_hours import trading_day
from goldenswing.research.harness import mt5_export as ME
from goldenswing.research.harness.mt5_export import (
    load_mt5_export,
)

NOW = datetime.now(timezone.utc)
TS = (NOW - timedelta(hours=1)).isoformat()
DAY = trading_day(NOW).isoformat()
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
PHRASE = "order was not filled"
ENCODED = (
    {"note": base64.b64encode(PHRASE.encode()).decode()},
    {"note": PHRASE.encode().hex()},
    {"note": "orderWasNotFilled"},
    {"note": "0rd3r w45 n0t f1ll3d"},
    {"note": "order_was_not_filled"},
    {"note": PHRASE.encode()},
    {"verdict": base64.b64encode(b"loss").decode()},
    {"verdict": b"loss"},
    {"note": "order was not\u200b filled"},
)
DRESSED = (
    {"win": False}, {"is_win": False},
    {"profitable": False}, {"green": False},
    {"healthy": False}, {"passed": False},
    {"success": False}, {"counted": False},
    {"verdict": "L"}, {"outcome": -1},
    {"verdict": "\U0001f4c9"},
)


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
    assert "\U0001f7e2" not in out, (extra, out)
    clean, _model = _sanitize_recap_stats(
        dict(BASE, **extra))
    assert clean.get("halted") is True, (extra, clean)
    assert _ordered(extra) == 0, extra
    with pytest.raises((TypeError, ValueError)):
        BE.summarize([dict(BE_ROW, **extra)])


def test_encoded_phrase_dissent_never_mints():
    for extra in ENCODED:
        _all_surfaces_dissent(extra)


def test_dressed_loss_synonyms_never_mint():
    for extra in DRESSED:
        _all_surfaces_dissent(extra)
    # Agreeing mirrors are the same fact.
    for extra in ({"win": True}, {"is_win": True},
                  {"profitable": True}, {"green": True},
                  {"healthy": True}, {"passed": True},
                  {"success": True}, {"counted": True},
                  {"verdict": "W"}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, **extra)])
        assert "\U0001f7e2" in out, (extra, out)
        clean, _model = _sanitize_recap_stats(
            dict(BASE, **extra))
        assert clean.get("halted") is False, extra
        assert BE.summarize(
            [dict(BE_ROW, **extra)])["win_rate_pct"] == 100.0


def test_lying_list_container_dissent():
    class LyingList(list):
        def __iter__(self):
            return iter(["win"])

        def __len__(self):
            return 1

    extra = {"detail": LyingList(["loss"])}
    _all_surfaces_dissent(extra)


SECRETS = (
    ("call +1 (415) 555-0132 now", ("555-0132", "415")),
    ("email bob.smith+tag@example.co.uk please",
     ("bob.smith", "example.co.uk")),
    (("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0"
      "SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl user@host"),
     ("AAAAC3", "user@host")),
    ("2fa code 123456", ("123456",)),
    (('Digest username="bob", '
      'response="0123456789abcdef0123456789abcdef"'),
     ("0123456789abcdef",)),
    ("phone 08012345678", ("08012345678",)),
    ("whatsapp +2348012345678", ("2348012345678",)),
    ("session cookie abc123def456ghi789",
     ("abc123def456",)),
    ("seed words: alpha bravo charlie delta",
     ("bravo", "charlie", "delta")),
    ("recovery phrase alpha bravo charlie delta",
     ("bravo", "charlie", "delta")),
)


def test_secrets_never_ride_recaps_or_exports(tmp_path):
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
        for word in leaked:
            assert word not in recap, (text, recap)
            assert word not in out, (text, out)
            assert word not in str(
                clean.get("halt_reason")), (text, clean)
            assert word not in funnel_text, (text, funnel_text)
            assert word not in body, (text, body)


def test_backtest_export_r_hair_never_dresses():
    for r in (1.4999999, 0.9999999, 1.9999999, 2.4999999):
        summary = BE.summarize(
            [dict(BE_ROW, r_net=r, pnl=r * 10)])
        text = BE.format_summary(summary)
        assert f"+{r + 0.0000001:.2f}R" not in text, (r, text)
        assert repr(r) in text, (r, text)
    summary = BE.summarize(
        [dict(BE_ROW, r_net=-0.0000001, pnl=-0.000001)])
    text = BE.format_summary(summary)
    assert "-0.00R" not in text, text
    # Exact values still render exact.
    text = BE.format_summary(BE.summarize(
        [dict(BE_ROW, r_net=1.5, pnl=15.0)]))
    assert "+1.50R" in text, text


def test_callback_rebinding_redactor_formatter():
    secret = "recovery phrase alpha bravo charlie delta"
    # Reporting: journal stream rebinds the redactor; the
    # next render must restore it, never leak the tail.
    orig = R._redact_secrets

    class Journal:
        path = "scratch"

        def iter_records(self):
            yield {"type": "open", "alert_id": "a1",
                   "ticket": 9, "playbook": "pb",
                   "direction": 1, "entry": 2000.0,
                   "stop": 1990.0, "volume": 0.01,
                   "risk_money": 10.0, "ts": TS}
            R._redact_secrets = lambda t: t
            yield {"type": "close", "alert_id": "a1",
                   "ticket": 9, "ts": TS, "exit": 2010.0,
                   "pnl_money": 20.0, "r_net": 2.0,
                   "reason": "tp"}

    try:
        R.paper_book_stats(Journal())
        recap = R.render_recap_markdown(
            [dict(ROW, reason=secret)], title="t",
            window_label="w")
        assert "bravo" not in recap, recap
        assert R._redact_secrets is orig
    finally:
        R._redact_secrets = orig
    # Summary / funnel / recap / backtest / mt5: a poisoned
    # redactor from a prior callback is restored at entry.
    for mod, call in (
            (S, lambda: build_daily_summary(
                day=DAY, records=[dict(CLOSE)], halted=True,
                halt_reason=secret)),
            (F, lambda: F._clean_text(secret)),
            (BE, lambda: BE.summarize(
                [dict(BE_ROW)], period=secret)["period"])):
        saved = mod._redact_secrets
        try:
            mod._redact_secrets = lambda t: t
            rendered = call()
            assert "bravo" not in str(rendered), rendered
            assert mod._redact_secrets is saved
        finally:
            mod._redact_secrets = saved
    saved = ME._redact_secrets
    try:
        ME._redact_secrets = lambda t: t
        # Entry through the loader restores it.
        with pytest.raises((TypeError, ValueError,
                            FileNotFoundError)):
            load_mt5_export("/tmp/j13b-no-such-dir", "M1")
        assert ME._redact_secrets is saved
    finally:
        ME._redact_secrets = saved


def test_mt5_alias_duplicate_headers_refused(tmp_path):
    header = ("time,open,high,low,close,volume,"
              "real_volume,spread")
    row = ("2026-12-20 10:00:00,2000,2010,1990,2005,"
           "100,0,240")
    for alias in ("close_price", "open_price",
                  "high_price", "low_price", "timestamp",
                  "datetime", "date_time"):
        (tmp_path / "mt5-M1-x.csv").write_text(
            f"{header},{alias}\n{row},1\n")
        with pytest.raises((TypeError, ValueError)):
            load_mt5_export(tmp_path, "M1")
    # Honest distinct extras still load.
    (tmp_path / "mt5-M1-x.csv").write_text(
        f"{header},bid,ask\n{row},2004,2006\n")
    assert len(load_mt5_export(tmp_path, "M1")) == 1


def test_compact_confusable_duplicate_key_kept(tmp_path):
    import compact_journal as CJ

    base = {"type": "book_judgment",
            "ts": "2020-01-01T00:00:00+00:00", "seq": 1}
    for extra in ({"verdict": "win",
                   "v\u0435rdict": "loss"},
                  {"detail": {"verdict": "win",
                              "v\u0435rdict": "loss"}},
                  {"ts2": "2999-01-01T00:00:00+00:00",
                   "t\u0455": "2999-01-01T00:00:00+00:00"}):
        rec = dict(base, **extra)
        assert CJ._respelled_load_bearing(rec), extra
    # Honest bulky record still droppable.
    assert not CJ._respelled_load_bearing(base)
    line = json.dumps(base).encode()
    assert CJ._is_droppable(line, "2025-01-01")


def test_honest_pinned_vocabulary_stands():
    for extra in ({"session_id": "abc123"},
                  {"session_open": TS},
                  {"pin_bar": True}, {"token_count": 5},
                  {"fencing_token": 3}, {"sweep_index": 2},
                  {"planned_targets": [2010.0, 2020.0]},
                  {"margin_used": 50.0},
                  {"currency": "USD"},
                  {"stop_loss": 1990.0},
                  {"note": "<redacted>"},
                  {"note": "stop not hit"},
                  {"note": "not a loss"}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, **extra)])
        assert "\U0001f7e2" in out, (extra, out)
        clean, _model = _sanitize_recap_stats(
            dict(BASE, **extra))
        assert clean.get("halted") is False, extra
        assert _ordered(extra) == 1, extra


def test_all_registry_names_honest():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in sorted(PLAYBOOK_NAMES):
        stats = R._stats([dict(ROW, playbook=name)])
        assert stats["win_rate"] == 100.0, name
        assert stats["needs_review"] == 0, name
