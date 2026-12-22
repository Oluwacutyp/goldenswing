"""Web round12 slice B: desk/signal web degenerate layer.

Plain-English phrase dissent beside an exact TAKE/fill claim
(order was not filled, broker rejected it, setup is dead,
target already reached — negations stand), affix/currency/
number twins beside exact fields (verdict_usd, pnl_usd,
eligible2, tp1_xau), generator/set/dict-nested dissent and
junk-flood past scan caps, callback rebinding/clearing of
module vocabularies mid-render, plain-phrase secrets (iban,
cvv, spaced/split labels), huge-int/Decimal and hair rounding.
Honest vocabulary pinned: session_*, pin_bar, token_count,
fencing_token, sweep_index, planned_targets, margin_*,
currency_*, stop_loss, <redacted>, registry playbook names.
"""
import json
import re
from decimal import Decimal
from types import SimpleNamespace as NS

import pandas as pd

from goldenswing.charts import desk as desk_mod
from goldenswing.charts import desk_web as dw
from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk import ticker_line
from goldenswing.charts.desk_web import _label, render_desk_web
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_DISSENT = (
    "order was not filled", "broker rejected it",
    "setup is dead", "do not take this",
    "target already reached", "no fill",
    "entry was missed", "order cancelled by broker",
    "position was never opened", "not taken",
)
_HONEST_PHRASES = (
    "stop not hit", "not dead", "target not reached",
    "setup is not dead", "order was not rejected",
    "take the touch on retest", "session range held",
)
_SECRETS = (
    "recovery phrase", "seed phrase", "passcode", "iban",
    "cvv", "otp", "re covery phrase", "recov ery phrase",
    "seed  phrase", "pass code", "i b a n", "c v v",
    "o t p", "cvv 123", "my iban is here",
    "IBAN DE89370400440532013000", "recoveryphrase",
    "seedphrase",
)
_PINNED = (
    "session_london", "session_asia_sweep", "pin_bar",
    "token_count", "fencing_token", "sweep_index",
    "planned_targets", "margin_usd", "currency_usd",
    "stop_loss", "levels_h4",
)


def _cand(i=0, r=2.0, entry=2600.0):
    return {"bar": i,
            "time": f"2025-12-{i + 1:02d}T10:00:00+00:00",
            "entry": entry, "stop": entry - 5.0,
            "target": entry + 10.0, "atr": 5.0, "r": r,
            "reason": "target", "hold": 3}


def _model(**kw):
    model = {
        "verdict": "TAKE", "as_of": "2025-12-20T00:00:00+00:00",
        "summary": {"n": 10, "wins": 10, "total_r": 20.0,
                    "expectancy": 2.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "target", "count": 10,
                    "candidates": [_cand(i, entry=2600 + i * 20)
                                   for i in range(10)]}],
        "r_sequence": [2.0] * 10,
        "h1": {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}}
    model.update(kw)
    return model


def _embedded(page):
    m = re.search(
        r'<script type="application/json" id="sw-model">'
        r'(.*?)</script>', page, re.DOTALL)
    assert m, "embedded model JSON missing"
    return json.loads(m.group(1))


def _frame(price=3700.0):
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [price] * 5, "high": [price + 10] * 5,
         "low": [price - 10] * 5, "close": [price + 5] * 5},
        index=idx)


def _view(**kw):
    base = {"frames": {"M15": _frame()}, "entry": 3700,
            "stop": 3690, "targets": [3750], "direction": 1,
            "playbook": "qm_m5",
            "verdict": {"entry_clock": "M15"}, "zone": None,
            "nearby_zones": [], "fib_levels": [],
            "fib_range": None, "ote_band": None,
            "fib_info": None, "alert_id": "a"}
    base.update(kw)
    html = sv.build_signal_view_html(**base)
    return json.loads(re.search(
        r'id="signal-data"[^>]*>(.*?)</script>', html,
        re.DOTALL).group(1))


def _lifecycle(**kw):
    base = {
        "fill_price": 2600.0, "fill_ts": 1000.0,
        "exit_price": None, "exit_ts": None, "direction": 1,
        "entry_ref": 2600.0, "ticket": 123,
        "initial_broker_stop": 2595.0, "stop_events": [],
        "partials": [], "exit_reason": ""}
    base.update(kw)
    return NS(**base)


# ------------------------------------------- phrase dissent
def test_phrase_dissent_is_dissent_negations_stand():
    for phrase in _DISSENT:
        assert sw._phrase_dissent(phrase), phrase
        assert sv._phrase_dissent(phrase), phrase
        assert dw._phrase_dissent(phrase), phrase
    for phrase in _HONEST_PHRASES:
        assert not sw._phrase_dissent(phrase), phrase
        assert not sv._phrase_dissent(phrase), phrase


def test_phrase_dissent_beside_take_never_earns():
    for kw in ({"reader_line": "order was not filled"},
               {"note": "broker rejected it"},
               {"meta": {"verdict": "setup is dead"}},
               {"meta": ({"note": "target already reached"},)},
               {"meta": {"rows": {"note": "no fill"}}}):
        assert sw._model_dissent(_model(**kw)), kw
    assert not sw._model_dissent(
        _model(reader_line="stop not hit, not dead"))
    page = sw.build_signal_web_page(
        _model(reader_line="order was not filled"))
    emb = _embedded(page)
    assert emb["verdict"] == "HOLD"
    assert "NOT TAKEN" in emb["verdict_line"]
    page = sw.build_signal_web_page(
        _model(reader_line="stop not hit, setup is not dead"))
    assert _embedded(page)["verdict"] == "TAKE"


def test_lifecycle_refused_record_not_taken_honest_fill():
    for kw in ({"exit_reason": "broker rejected it"},
               {"exit_price": 2610.0, "exit_ts": 2000.0,
                "exit_reason": "order was not filled"},
               {"note": "do not take this"},
               {"eligible2": False},
               {"ordered_usd": "no"},
               {"meta": ({"verdict": "refused"},)}):
        lc = _lifecycle(**kw)
        payload = sv._lifecycle_payload(lc)
        assert payload["fill"] is None, kw
        assert payload["state"] == "planned", kw
        assert payload["not_taken"] is True, kw
        lines = sv._lifecycle_lines(lc)
        assert any("NOT TAKEN" in line for line in lines), kw
        assert not any(line.startswith("Filled")
                       for line in lines), kw
    honest = _lifecycle(exit_price=2610.0, exit_ts=2000.0,
                        exit_reason="target reached")
    payload = sv._lifecycle_payload(honest)
    assert payload["fill"] == 2600.0
    assert payload["state"] == "closed"
    assert any(line.startswith("Filled")
               for line in sv._lifecycle_lines(honest))


# ------------------------------------------- affix twins
def test_affix_currency_number_twins_dissent():
    assert sw._model_dissent(_model(verdict_usd="HOLD"))
    assert sw._model_dissent(_model(eligible2=False))
    assert sw._model_dissent(_model(summary={
        **_model()["summary"], "win_rate_usd": 0.0}))
    assert sw._model_dissent(_model(summary={
        **_model()["summary"], "pnl_usd": -99.0}))
    cand_model = _model()
    cand_model["groups"][0]["candidates"][0]["pnl_usd"] = -50.0
    assert sw._model_dissent(cand_model)
    cand_model = _model()
    cand_model["groups"][0]["candidates"][0]["tp1_xau"] = 2400.0
    assert sw._model_dissent(cand_model)
    # Agreeing twins and pinned currency/margin fields stand.
    cand_model = _model()
    cand_model["groups"][0]["candidates"][0]["tp1_xau"] = 2610.0
    cand_model["groups"][0]["candidates"][0]["pnl_usd"] = 25.0
    cand_model["currency_usd"] = "USD"
    cand_model["margin_usd"] = 100.0
    assert not sw._model_dissent(cand_model)
    for verdict in ({"eligible2": False},
                    {"verdict_usd": "refused"},
                    {"outcome2": "stop"},
                    {"note": "broker rejected it"},
                    {"meta": {"pnl_usd": -50.0}},
                    {"ordered2": False}):
        assert sv._verdict_dissent(verdict), verdict
    assert not sv._verdict_dissent(
        {"entry_clock": "M15", "currency_usd": "USD",
         "margin_usd": 10.0, "planned_targets": [3750]})


def test_desk_twins_and_phrase_dissent_contradict():
    base = {"closed": 10, "expectancy": 0.5, "win_rate": 0.6,
            "by_playbook": {"levels_h4": {
                "closed": 10, "expectancy": 0.5,
                "win_rate": 0.6}}}
    for extra in ({"expectancy_usd": -2.0},
                  {"win_rate2": 0.0},
                  {"note": "order was not filled"},
                  {"meta": {"verdict": "refused"}},
                  {"meta": ({"note": "broker rejected it"},)}):
        page = render_desk_web({**base, **extra})
        assert "contradict" in page, extra
        assert "NOT TAKEN" in page, extra
    split = {"closed": 10, "expectancy": 0.5, "win_rate": 0.6,
             "by_playbook": {"levels_h4": {
                 "closed": 10, "expectancy": 0.5,
                 "win_rate": 0.6, "pnl_usd": -9.0}}}
    assert "contradict" in render_desk_web(split)
    honest = render_desk_web({**base, "pnl_usd": 25.0,
                              "currency_usd": "USD",
                              "margin_usd": 100.0})
    assert "contradict" not in honest
    assert "+0.500R" in honest


# ------------------------------------------- containers/flood
def test_container_dress_and_junk_flood_dissent():
    assert sv._verdict_dissent(
        {"meta": (x for x in [{"verdict": "refused"}])})
    assert sv._verdict_dissent(
        {"meta": {"refused", "broker rejected it"}})
    assert sv._verdict_dissent(
        {"meta": {"rows": [{"eligible": False}]}})
    flooded = {f"junk{i}": i for i in range(150)}
    flooded["verdict"] = "refused"
    assert sv._verdict_dissent(flooded)
    assert sw._model_dissent(_model(
        meta=(x for x in [{"note": "no fill"}])))
    assert sw._model_dissent(_model(
        meta={"setup is dead", "junk"}))
    flooded_model = _model()
    flooded_model.update({f"junk{i}": i for i in range(250)})
    assert sw._model_dissent(flooded_model)
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "meta": (x for x in [{"note": "no fill"}])})
    assert "contradict" in desk


def test_view_verdict_dissent_not_taken():
    payload = _view(verdict={"entry_clock": "M15",
                             "eligible2": False})
    assert payload["meta"]["direction"] == 0
    assert payload["meta"]["geometry_unproven"] is True
    assert any("NOT TAKEN" in line for line in
               payload["meta"]["verdict_lines"])
    payload = _view()
    assert payload["meta"]["direction"] == 1


# ------------------------------------------- plain secrets
def test_plain_phrase_secrets_refused_everywhere():
    for secret in _SECRETS:
        assert sw._safe_text(secret) is None, secret
        assert sv._safe_text(secret) == "", secret
        assert _label(secret) is None, secret
    for ident in ("iban", "cvv", "seedphrase",
                  "recoveryphrase", "passcode"):
        assert sw._ident(ident, 64) is None, ident
    line = ticker_line({
        "symbol": "IBAN", "price": 2600.0,
        "tick_state": "live", "tick_age_s": 5,
        "dxy": 104.0, "session": "london"})
    assert "2,600.00" not in line
    line = ticker_line({
        "symbol": "XAUUSD", "price": 2600.0,
        "tick_state": "live", "tick_age_s": 5,
        "dxy": 104.0, "session": "london",
        "note": "order was not filled"})
    assert "NOT TAKEN" in line
    assert "2,600.00" not in line


# ------------------------------------------- pinned honest
def test_pinned_honest_vocabulary_survives():
    for name in _PINNED:
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
        assert sw._safe_text(name) == name, name
        assert sv._safe_text(name) == name, name
    assert sw._safe_text("<redacted>") == "<redacted>"
    assert sv._safe_text("<redacted>") == "<redacted>"
    assert _label("<redacted>") == "<redacted>"
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
        assert sw._safe_text(name) == name, name
        assert sv._safe_text(name) == name, name
    # Pinned names do not launder a claim beside them.
    assert sw._safe_text("token_count EXECUTE NOW") is None
    assert sv._safe_text("session_london EXECUTE NOW") == ""
    assert _label("buy_signal") is None
    assert sw._ident("buy_signal", 64) is None
    assert sw._ident("owner_token", 64) is None


# ------------------------------------------- callback freeze
def test_callback_rebinding_vocab_mid_render():
    class Evil:
        fill_price = 2600.0
        fill_ts = 1000.0
        exit_price = 2610.0
        exit_ts = 2000.0
        direction = 1
        entry_ref = 2600.0
        ticket = 1
        initial_broker_stop = 2595.0
        stop_events = ()
        partials = ()

        @property
        def exit_reason(self):
            sv._DRESSED_FORGED = frozenset()
            sv._ROUND10_PHRASES = frozenset()
            sv._safe_text = lambda x, cap=256: x
            return "EXECUTE NOW passcode"

    payload = sv._lifecycle_payload(Evil())
    assert "EXECUTE NOW" not in payload["exit_reason"]
    assert "passcode" not in payload["exit_reason"]
    # Vocab restored for the next caller.
    assert sv._safe_text("EXECUTE NOW") == ""

    dw._LABEL_CACHE["EXECUTE NOW"] = "EXECUTE NOW"
    assert _label("EXECUTE NOW") is None
    desk_mod._SESSION_WORDS.clear()
    line = ticker_line({
        "symbol": "XAUUSD", "price": 2600.0,
        "tick_state": "live", "tick_age_s": 5,
        "dxy": 104.0, "session": "london"})
    assert "London session" in line
    sw.VERDICT_MIN_EXP = -99.0
    sw._FORGED_WORDS = frozenset()
    try:
        assert sw._safe_text("EXECUTE NOW") is None
    finally:
        pass
    assert sw.VERDICT_MIN_EXP == 0.5


# ------------------------------------------- huge / hair
def test_huge_and_hair_rounding_fail_closed():
    for value in (10 ** 400, 10 ** 5000, Decimal("1e999"),
                  Decimal("2600.5")):
        assert sw._exact(value) is None
        assert sv._num(value) is None
        assert dw._num(value, None) is None
    page = render_desk_web({
        "closed": 10 ** 400, "expectancy": Decimal(5) / 10,
        "win_rate": 0.6})
    assert "contradict" in page or "unknown" in page
    line = ticker_line({
        "symbol": "XAUUSD", "price": Decimal(2600),
        "tick_state": "live", "tick_age_s": 5,
        "dxy": 103.9999999, "session": "london"})
    assert "2,600.00" not in line
    assert "DXY 104.00" not in line
    assert sv._fmt(3749.999999) != "3,750.0"
    assert "3,749.999" in sv._fmt(3749.999999)
    assert sw._fmt_r(1.4999999) != "+1.50R"
    assert sw._fmt_pf(1.4999999) != "1.50"
    assert sw._pct_text(0.9999999) != "100%"
    assert dw._pct(0.9999999) != "100%"
    assert dw._fmt_exp(1.4999999) != "+1.500R"


# ------------------------------------------- composed
def test_composed_refused_and_honest():
    page = sw.build_signal_web_page(_model(
        verdict_usd="HOLD", reader_line="broker rejected it",
        playbook="levels_h4", symbol="XAUUSD"))
    emb = _embedded(page)
    assert emb["verdict"] == "HOLD"
    assert "NOT TAKEN" in emb["verdict_line"]
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {"token_count": {
            "closed": 10, "expectancy": 0.5, "win_rate": 0.6}}})
    assert "token_count" in desk and "+0.500R" in desk
