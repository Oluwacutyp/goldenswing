"""Journal round12 slice B: reporting/recap/funnel/summary.

Round11 closed verdict synonyms, foreign populations,
future closes, Decimal hair wins, foreign-scale synonyms,
duplicate identity and secret punctuation dress.  Round12
probes the dress family proven in sibling organs:
plain-English phrase dissent beside a booked win,
affix/currency/number twins, generator/set/dict-nested
container dissent and junk floods past caps, callback
rebinding of vocabularies/thresholds/label caches
mid-grade, plain-phrase secrets, and hair rounding across
the 1.50R / 100% lines.  Fail-closed: dissent names
needs_review / not-green / halt / unresolved, never mints;
honest negations and pinned vocabulary stand.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from goldenswing.alerts import summary as S
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts import recap as C
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.execution import funnel as F
from goldenswing.execution import reporting as R
from goldenswing.execution.funnel import summarize_evaluations
from goldenswing.live.market_hours import trading_day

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
PHRASES = ("order was not filled", "broker rejected it",
           "setup is dead", "we lost money on this",
           "do not count this", "exclude this from stats",
           "this trade never happened",
           "we did not take this")
NEGATIONS = ("stop not hit", "not a loss",
             "setup is not dead", "broker did not reject it",
             "not refused", "never rejected")


def _unproven(stats):
    return stats.get("needs_review", 0) >= 1 \
        or stats.get("win_rate") is None


def _ordered(extra_decision=None, extra_event=None):
    ev = dict(EV)
    ev["decision"] = dict(EV["decision"],
                          **(extra_decision or {}))
    ev.update(extra_event or {})
    out = summarize_evaluations([ev])
    return out["totals"]["terminal"]["ordered"]


# ------------------------------------------------ phrase dissent

def test_reporting_phrase_dissent_never_mints_win():
    for phrase in PHRASES:
        for key in ("note", "reason", "detail", "comment"):
            stats = R._stats([dict(ROW, **{key: phrase})])
            assert _unproven(stats), (key, phrase, stats)
    for phrase in NEGATIONS:
        stats = R._stats([dict(ROW, note=phrase)])
        assert stats["win_rate"] == 100.0, phrase
        assert stats["needs_review"] == 0, phrase


def test_summary_phrase_dissent_not_green():
    for phrase in PHRASES:
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, note=phrase)])
        assert "🟢" not in out, (phrase, out)
        assert "Win rate today: 100%" not in out, phrase
    for phrase in NEGATIONS:
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, note=phrase)])
        assert "🟢" in out, (phrase, out)


def test_recap_phrase_dissent_not_healthy():
    for phrase in PHRASES:
        for key in ("note", "detail", "headline"):
            clean, _model = _sanitize_recap_stats(
                dict(BASE, **{key: phrase}))
            assert clean.get("halted") is True, \
                (key, phrase, clean)
    for phrase in NEGATIONS:
        clean, _model = _sanitize_recap_stats(
            dict(BASE, note=phrase))
        assert clean.get("halted") is False, phrase


def test_funnel_phrase_dissent_not_ordered():
    for phrase in PHRASES:
        assert _ordered({"note": phrase}) == 0, phrase
        assert _ordered(None, {"note": phrase}) == 0, phrase
    for phrase in NEGATIONS:
        assert _ordered({"note": phrase}) == 1, phrase
        assert _ordered(None, {"note": phrase}) == 1, phrase


# ------------------------------------------------ affix twins

AFFIX = (("verdict2", "loss"), ("outcome2", "loss"),
         ("verdict_usd", "loss"), ("outcome_xau", "loss"),
         ("pnl2", -50.0), ("pnl_usd", -50.0),
         ("r_net2", -5.0), ("win_rate2", 0.0),
         ("losses2", 5), ("wins_usd", 0))


def test_affix_twins_never_mint():
    for key, value in AFFIX:
        stats = R._stats([dict(ROW, **{key: value})])
        assert _unproven(stats), (key, value, stats)
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, **{key: value})])
        assert "🟢" not in out, (key, value, out)
        clean, _model = _sanitize_recap_stats(
            dict(BASE, **{key: value}))
        assert clean.get("halted") is True, (key, value)
        assert _ordered({key: value}) == 0, (key, value)
    # Agreeing affix twins are the same fact.
    stats = R._stats([dict(ROW, verdict2="win",
                           pnl_usd=20.0, win_rate2=100.0)])
    assert stats["win_rate"] == 100.0
    assert stats["needs_review"] == 0
    assert _ordered({"eligible2": True}) == 1
    assert _ordered({"eligible2": False}) == 0


# ------------------------------------------------ containers

def test_container_dissent_flattened_bounded():
    def gen_phrase():
        yield "order was not filled"

    def gen_verdict():
        yield {"verdict": "loss"}

    extras = (
        {"detail": {"loss"}},
        {"detail": {("verdict", "loss")}},
        {"detail": [("verdict", "loss")]},
        {"detail": gen_phrase()},
        {"a": {"b": {"c": {"note": "setup is dead"}}}},
        {"detail": [{f"k{i}": i} for i in range(1500)]
         + [{"verdict": "loss"}]},
    )
    for extra in extras:
        stats = R._stats([dict(ROW, **extra)])
        assert _unproven(stats), (extra, stats)
    for extra in ({"detail": {"loss"}},
                  {"detail": {("verdict", "loss")}},
                  {"detail": gen_phrase()},
                  {"detail": [{f"k{i}": i}
                              for i in range(1500)]
                   + [{"verdict": "loss"}]}):
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, **extra)])
        assert "🟢" not in out, (extra, out)
        clean, _model = _sanitize_recap_stats(
            dict(BASE, **extra))
        assert clean.get("halted") is True, extra
    assert _ordered({"detail": gen_verdict()}) == 0
    assert _ordered(
        {"a": {"b": {"c": {"verdict": "loss"}}}}) == 0
    assert _ordered(None, {"detail": gen_phrase()}) == 0
    # Junk flood past the cap is unreadable dissent in
    # every organ, never a clean grade.
    flood = {"detail": [{f"k{i}": i}
                        for i in range(20000)]}
    assert _unproven(R._stats([dict(ROW, **flood)]))
    out = build_daily_summary(
        day=DAY, records=[dict(CLOSE, **flood)])
    assert "🟢" not in out, out
    clean, _model = _sanitize_recap_stats(dict(BASE, **flood))
    assert clean.get("halted") is True
    assert _ordered(flood) == 0


# ------------------------------------------------ callback rebind

def test_callback_rebinding_cannot_forge_clean():
    # Summary: generator rebinds vocabularies mid-stream.
    orig = (S._LOSS_VOCAB, S._VERDICT_KEYS, S.MAX_MONEY)

    def gen_summary():
        yield dict(CLOSE, verdict="loss",
                   pnl_money=10 ** 12)
        S._LOSS_VOCAB = frozenset()
        S._VERDICT_KEYS = frozenset()
        S.MAX_MONEY = 10 ** 18
        yield {"type": "note", "ts": TS}

    try:
        out = build_daily_summary(day=DAY,
                                  records=gen_summary())
        assert "🟢" not in out, out
        assert S._LOSS_VOCAB == orig[0]
        assert S.MAX_MONEY == orig[2]
    finally:
        S._LOSS_VOCAB, S._VERDICT_KEYS, S.MAX_MONEY = orig

    # Reporting: journal stream rebinds mid-scan.
    orig_r = (R._LOSS_VOCAB, R._VERDICT_KEYS)

    class Journal:
        path = "scratch"

        def iter_records(self):
            yield {"type": "open", "alert_id": "a1",
                   "ticket": 9, "playbook": "pb",
                   "direction": 1, "entry": 2000.0,
                   "stop": 1990.0, "volume": 0.01,
                   "risk_money": 10.0, "ts": TS}
            R._LOSS_VOCAB = set()
            R._VERDICT_KEYS = set()
            yield {"type": "close", "alert_id": "a1",
                   "ticket": 9, "ts": TS, "exit": 2010.0,
                   "pnl_money": 20.0, "r_net": 2.0,
                   "reason": "tp", "verdict": "loss"}

    try:
        stats = R.paper_book_stats(Journal())
        assert stats["book"]["needs_review"] >= 1, stats
        assert R._LOSS_VOCAB == orig_r[0]
    finally:
        R._LOSS_VOCAB, R._VERDICT_KEYS = orig_r

    # Funnel: generator clears phrase/refusal vocabularies.
    orig_f = (F._PHRASE_DISSENT, F._REFUSAL_TOKENS)

    def gen_funnel():
        yield dict(EV)
        F._PHRASE_DISSENT = ()
        F._REFUSAL_TOKENS = frozenset()
        ev = dict(EV, alert_id="e2")
        ev["decision"] = dict(EV["decision"],
                              note="order was not filled")
        yield ev

    try:
        out = summarize_evaluations(gen_funnel())
        assert out["totals"]["terminal"]["ordered"] == 1, out
        assert out["totals"]["terminal"]["unresolved"] == 1
        assert F._PHRASE_DISSENT == orig_f[0]
    finally:
        F._PHRASE_DISSENT, F._REFUSAL_TOKENS = orig_f

    # Recap: poisoned vocabularies from a prior callback
    # are restored at entry, never graded with.
    orig_c = (C._RECAP_KEYS, C._RECAP_SECRET_SQ)
    try:
        C._RECAP_KEYS = ()
        C._RECAP_SECRET_SQ = frozenset()
        clean, _model = _sanitize_recap_stats(
            dict(BASE, verdict="loss"))
        assert clean.get("halted") is True, clean
        assert C._RECAP_KEYS == orig_c[0]
    finally:
        C._RECAP_KEYS, C._RECAP_SECRET_SQ = orig_c


# ------------------------------------------------ secrets / hair

def test_plain_phrase_secrets_never_ride_text():
    for text, leaked in (
            ("recovery phrase alpha bravo charlie delta",
             ("bravo", "charlie", "delta")),
            ("seed phrase alpha bravo charlie",
             ("bravo", "charlie")),
            ("passcode 123456", ("123456",)),
            ("my passcode is 987654", ("987654",)),
            ("iban DE89 3704 0044 0532 0130 00",
             ("3704", "0044", "0532", "0130")),
            ("cvv 987", ("987",)),
            ("card cvv is 123", ("123",))):
        recap = R.render_recap_markdown(
            [dict(ROW, reason=text)], title="t",
            window_label="w")
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE)], halted=True,
            halt_reason=text)
        clean, _model = _sanitize_recap_stats(
            dict(BASE, halted=True, halt_reason=text))
        funnel_text = F._clean_text(text)
        for word in leaked:
            assert word not in recap, (text, recap)
            assert word not in out, (text, out)
            assert word not in str(clean.get("halt_reason")), \
                (text, clean)
            assert word not in funnel_text, (text, funnel_text)


def test_hair_rounding_never_dresses_threshold():
    recap = R.render_recap_markdown(
        [dict(ROW, r_net=1.4999999)], title="t",
        window_label="w")
    assert "+1.50R" not in recap, recap
    assert "1.4999999" in recap or "+1.49" in recap
    out = build_daily_summary(
        day=DAY, records=[dict(CLOSE, r_net=1.4999999)])
    assert "+1.50R" not in out, out
    _clean, model = _sanitize_recap_stats(
        dict(BASE, r_net=1.4999999))
    assert "+1.50R" not in str(model.get("pnl_sub")), model
    assert R._win_fmt(99.99999) != "100"
    _clean, model = _sanitize_recap_stats(dict(
        BASE, trades=100000, wins=99999, losses=1,
        win_rate=99.99999))
    assert model["win_rate_text"] != "100%", model
    # Exact threshold still renders exact.
    recap = R.render_recap_markdown(
        [dict(ROW, r_net=1.5)], title="t", window_label="w")
    assert "+1.50R" in recap, recap


# ------------------------------------------------ honest pinned

def test_honest_pinned_vocabulary_stands():
    for extra in ({"session_id": "abc123"},
                  {"session_open": TS},
                  {"pin_bar": True}, {"token_count": 5},
                  {"fencing_token": 3}, {"sweep_index": 2},
                  {"planned_targets": [2010.0, 2020.0]},
                  {"margin_used": 50.0},
                  {"currency": "USD"},
                  {"currency_pair": "XAUUSD"},
                  {"stop_loss": 1990.0},
                  {"note": "<redacted>"}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE, **extra)])
        assert "🟢" in out, (extra, out)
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
        assert _ordered(None, {"playbook": name}) == 1, name


# ------------------------------------------------ composed

def test_composed_rows_to_stats_summary_recap_funnel():
    class Journal:
        path = "scratch"

        def iter_records(self):
            yield {"type": "open", "alert_id": "a1",
                   "ticket": 9, "playbook": "pb",
                   "direction": 1, "entry": 2000.0,
                   "stop": 1990.0, "volume": 0.01,
                   "risk_money": 10.0, "ts": TS}
            yield {"type": "close", "alert_id": "a1",
                   "ticket": 9, "ts": TS, "exit": 2010.0,
                   "pnl_money": 20.0, "r_net": 2.0,
                   "reason": "tp",
                   "note": "order was not filled"}

    stats = R.paper_book_stats(Journal())
    assert stats["book"]["needs_review"] >= 1, stats
    out = build_daily_summary(
        day=DAY,
        records=[dict(CLOSE, note="order was not filled")])
    assert "🟢" not in out, out
    clean, _model = _sanitize_recap_stats(
        dict(BASE, note="order was not filled"))
    assert clean.get("halted") is True
    assert _ordered({"note": "order was not filled"}) == 0
    # The honest fill renders TAKE/win everywhere.
    stats = R._stats([dict(ROW)])
    assert stats["win_rate"] == 100.0
    assert stats["needs_review"] == 0
    assert _ordered() == 1
