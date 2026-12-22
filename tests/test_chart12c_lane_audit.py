"""Charts round12 slice C: signal/evidence/pages audit.

Plain-English phrase dissent beside exact claims, affix /
currency / number twins, container/generator/set/nested
dissent and junk floods, callback vocab/cache tampering,
plain-phrase secrets, huge-int/Decimal hairs, CoW frames.
Honest pinned names and all 139 registry names survive.
"""
import json
import re
import tempfile
import time
from decimal import Decimal
from pathlib import Path

import pandas as pd

from goldenswing.charts import evidence_surface as ev
from goldenswing.charts import reader_page as rp
from goldenswing.charts import safe_json as sj
from goldenswing.charts import signal_model as sm
from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw
from goldenswing.charts import study_page as sp

LEAK = "LEAK" + "ME12345"
PHRASES = (
    "order was not filled", "broker rejected it",
    "setup is dead", "do not take this",
    "target already reached", "this is bitcoin, not gold",
    "feed disconnected", "bar still forming")
NEGATIONS = (
    "stop not hit", "setup is not dead",
    "target not reached", "feed not disconnected",
    "bar not forming", "not dead")


def _frame():
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [3700.0] * 5, "high": [3710.0] * 5,
         "low": [3690.0] * 5, "close": [3705.0] * 5},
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


def _bars(n=60):
    end = int(time.time()) - 3600
    return [{"time": end - (n - 1 - i) * 3600,
             "open": 3700.0, "high": 3705.0, "low": 3695.0,
             "close": 3700.0, "volume": 1} for i in range(n)]


def test_phrase_dissent_every_surface_negations_stand():
    for phrase in PHRASES:
        assert sv._phrase_dissent(phrase), phrase
        assert sw._phrase_dissent(phrase), phrase
        assert ev._phrase12(phrase), phrase
        assert rp._phrase12(phrase), phrase
        assert sp._phrase12(phrase), phrase
        # Beside an exact TAKE the plan is withdrawn.
        payload = _view(verdict={
            "entry_clock": "M15", "verdict": "TAKE",
            "note": phrase})
        assert payload["meta"]["direction"] == 0, phrase
        assert sw._model_dissent(
            {"verdict": "TAKE", "note": phrase}), phrase
        row = {"tf": "H1", "state": "agree",
               "bias_word": "long", "phase": "trend",
               "poc": 3700, "reaction": "ok",
               "bars_count": 60}
        reader = {"available": True,
                  "verdict_line": "all timeframes agree long",
                  "validity_line": phrase, "rows": [row]}
        assert rp._clean_reader(
            reader, anchor=3700)["available"] is False, phrase
        assert sw._clean_reader(
            reader, last_close=3700)["available"] is False, \
            phrase
        # A MEASURED evidence note carrying the phrase is
        # not measured.
        assert ev._state_of(
            {"notes": "MEASURED exp +0.6 " + phrase}) \
            == "uncertain", phrase
    for phrase in NEGATIONS:
        assert not sv._phrase_dissent(phrase), phrase
        assert not sw._phrase_dissent(phrase), phrase
        assert not ev._phrase12(phrase), phrase
        assert not rp._phrase12(phrase), phrase
        assert not sp._phrase12(phrase), phrase
    payload = _view(verdict={
        "entry_clock": "M15", "note": "stop not hit"})
    assert payload["meta"]["direction"] == 1
    # Study page: dissent in the ledger flattens the arrow.
    cfg = {"style": "signal", "bars": _bars(),
           "header": {"instrument": "XAUUSD",
                      "timeframe": "H1", "direction": 1,
                      "entry": 3700, "stop": 3690,
                      "targets": [3750], "score_value": 70,
                      "is_golden": True},
           "lines": [], "ledger": ["broker rejected it"]}
    assert "▲ LONG" not in sp.build_chart_page(cfg)
    cfg["ledger"] = ["stop not hit"]
    assert "▲ LONG" in sp.build_chart_page(cfg)


def test_affix_currency_number_twins_fail_closed():
    cases = (
        {"verdict": "TAKE", "verdict_usd": "refused"},
        {"eligible": True, "eligible2": False},
        {"pnl": 10, "pnl_xau": -5},
        {"target": 3750, "tp1_xau": 1.08},
        {"symbol": "XAUUSD", "symbol_usd": "EURUSD"},
        {"symbol": "XAUUSD", "instrument_usd": "BTCUSD"},
        {"close": 3700, "close_v2": 1.08},
        {"close": 3700, "eur_close": 1.08},
        {"close": 3700, "close_usd": 1.08},
        {"verdict": "TAKE", "symbol_usd": "EURUSD"},
        {"verdict": "TAKE", "close_v2": 1.08},
    )
    for case in cases:
        assert sv._scan_dissent(case, 0, [20000]), case
        assert sw._scan_dissent(case, 0, [20000]), case
    # Agreeing twins stand.
    for case in ({"symbol": "XAUUSD",
                  "symbol_usd": "XAUUSD"},
                 {"close": 3700, "close_v2": 3700},
                 {"verdict": "TAKE",
                  "verdict_usd": "TAKE"}):
        assert not sv._scan_dissent(case, 0, [20000]), case
        assert not sw._scan_dissent(case, 0, [20000]), case
    payload = _view(verdict={
        "entry_clock": "M15", "symbol": "XAUUSD",
        "symbol_usd": "EURUSD"})
    assert payload["meta"]["direction"] == 0
    # Reader page twin: foreign symbol twin beside gold
    # bars draws no clean gold chart.
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "reader.html"
        model = {"symbol": "XAUUSD",
                 "symbol_usd": "EURUSD", "tf": "H1",
                 "title": "hot_scalp", "note": "",
                 "bars": _bars(), "fib": [],
                 "levels": [{"label": "entry",
                             "price": 3700,
                             "color": "#0f0"}],
                 "trendlines": [], "rsi": [],
                 "markers": [], "reader": None}
        assert rp.build_reader_chart_page(
            model, path=out) is not None
        page = out.read_text()
        assert '"levels":[]' in page.replace(" ", ""), page
    # Study cfg twin flattens too.
    cfg = {"style": "signal", "bars": _bars(),
           "symbol": "XAUUSD", "symbol_usd": "EURUSD",
           "header": {"instrument": "XAUUSD",
                      "timeframe": "H1", "direction": 1,
                      "entry": 3700, "stop": 3690,
                      "targets": [3750], "score_value": 70},
           "lines": [], "ledger": []}
    assert "▲ LONG" not in sp.build_chart_page(cfg)


def test_container_generator_set_nested_and_flood():
    deep = "broker rejected it"
    for _ in range(15):
        deep = [deep]
    nodes = (
        deep,
        [[{"note": "feed disconnected"}]],
        {"a": {"b": {"note": "setup is dead"}}},
        {"broker rejected it"},
        frozenset(["bar still forming"]),
        [{"junk": i} for i in range(6000)],
        {"rows": [{"junk": i} for i in range(6000)]},
    )
    for node in nodes:
        assert sv._scan_dissent(node, 0, [20000]), type(node)
        assert sw._scan_dissent(node, 0, [60000]), type(node)
    for make in (lambda: (x for x in
                          [{"note": "do not take this"}]),
                 lambda: ({"junk": i}
                          for i in range(6000))):
        assert sv._scan_dissent(make(), 0, [20000])
        assert sw._scan_dissent(make(), 0, [60000])

    def infinite():
        i = 0
        while True:
            i += 1
            yield {"junk": i}

    assert sv._scan_dissent(infinite(), 0, [20000])
    # Honest small containers stand.
    assert not sv._scan_dissent(
        {"note": "stop not hit", "rows": [{"x": 1}]},
        0, [20000])


def test_plain_phrase_secrets_never_render():
    iban = "DE89 3704 0044 0532 0130 00"
    secrets = (
        f"recovery phrase tail {LEAK}",
        f"seed phrase tail {LEAK}",
        f"recovery {LEAK}", f"seed tail {LEAK}",
        f"seed words {LEAK}", f"backup codes {LEAK}",
        f"passcode {LEAK}", f"pass code {LEAK}",
        f"one time code {LEAK}", f"otp {LEAK}",
        f"cvv {LEAK}", f"c v v {LEAK}",
        f"p a s s c o d e {LEAK}", f"o t p {LEAK}",
        f"re covery phrase {LEAK}",
        f"iban {iban}", iban,
        "i b a n DE89370400440532013000",
    )
    for secret in secrets:
        outs = (
            sv._safe_text(secret), sw._safe_text(secret),
            rp._text(secret), sp._text(secret),
            ev._text(secret), sm._safe_text(secret),
            sj.redact_secret_text(secret),
            sj.dumps_strict({"label": secret}),
            sj.dumps_for_html({"label": secret}))
        for out in outs:
            assert LEAK not in str(out), (secret, out)
            assert "DE89" not in str(out), (secret, out)
            assert "3704" not in str(out), (secret, out)
    for key in ("passcode", "cvv", "iban", "otp",
                "recovery_phrase", "seed_phrase"):
        assert sj.is_secret_key(key), key
        assert LEAK not in sj.dumps_strict({key: LEAK}), key


def test_honest_names_and_registry_survive():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    honest = (
        "session_open", "session_high", "session_range",
        "pin_bar", "token_count", "fencing_token",
        "sweep_index", "planned_targets", "margin_used",
        "currency_pair", "stop_loss", "<redacted>")
    for name in honest + tuple(PLAYBOOK_NAMES):
        assert name in sv._safe_text(name), name
        assert name in (sw._safe_text(name) or ""), name
        assert name in rp._text(name) or \
            name.strip("<>") in rp._text(name), name
        assert name in sp._text(name) or \
            name.strip("<>") in sp._text(name), name
        assert name in ev._text(name) or \
            name.strip("<>") in ev._text(name), name
        assert name in sm._safe_text(name), name
        assert name in sj.redact_secret_text(name), name
    for name in honest:
        if name != "<redacted>":
            assert not sj.is_secret_key(name), name
    assert "session range held" in rp._text(
        "session range held")
    assert "recovery rally" in sm._safe_text(
        "recovery rally into resistance")


def test_callback_tampering_cannot_forge_or_leak():
    # Evil dict clearing vocabularies mid-scan (signal).
    class EvilSv(dict):
        def items(self):
            sv._DISSENT_PHRASES = ()
            sv._TWIN_CANON.clear()
            sv._SECRET_PLAIN = frozenset()
            return super().items()

    assert sv._verdict_dissent(EvilSv(
        verdict="TAKE", note="feed disconnected"))
    assert sv._phrase_dissent("broker rejected it")
    assert LEAK not in sv._safe_text(f"otp {LEAK}")

    class EvilSw(dict):
        def items(self):
            sw._DISSENT_PHRASES = ()
            sw._TWIN_CANON.clear()
            sw._safe_text = lambda *a, **k: "TAKE clean"
            return super().items()

    assert sw._model_dissent(EvilSw(
        verdict="TAKE", symbol="XAUUSD",
        symbol_usd="EURUSD"))
    assert sw._phrase_dissent("broker rejected it")
    assert LEAK not in (sw._safe_text(f"otp {LEAK}") or "")

    # safe_json: clearing vocab / regex / label-cache and
    # poisoning the redact cache mid-render.
    class EvilJson(dict):
        def items(self):
            sj._SECRET_WORDS = frozenset()
            sj._REDACT_CACHE[f"otp {LEAK}"] = f"otp {LEAK}"
            sj._REDACT_CACHE["swing high"] = "TAKE"
            return super().items()

    out = sj.dumps_strict(EvilJson(
        password=LEAK, label=f"otp {LEAK}",
        note="swing high"))
    assert LEAK not in out, out
    assert "TAKE" not in out, out
    assert LEAK not in sj.redact_secret_text(f"otp {LEAK}")
    assert sj.redact_secret_text("swing high") == "swing high"
    assert sj.is_secret_key("password")

    # signal_model: formatter callback clearing vocab.
    class LC:
        pass

    lc = LC()
    lc.direction = 1
    lc.fill_price = 3700.0
    lc.entry_ref = 3700.0
    lc.initial_broker_stop = 3690.0
    lc.structural_stop = 3690.0
    lc.exit_price = None
    lc.targets = (3750.0,)
    lc.stop_events = ()
    lc.partials = ()

    def evil_fmt(v):
        sm._DRESSED_FORGED = frozenset()
        sm._SECRET_TEXT = None
        return f"{v:,.1f}"

    specs = sm.trade_label_specs(lc, fmt=evil_fmt)
    assert specs
    assert sm._safe_text(f"otp {LEAK}") == ""
    assert sm._safe_text("hot_scalp") == "hot_scalp"

    # Pages: clearing frozen dicts in place mid-render.
    row = {"tf": "H1", "state": "agree",
           "bias_word": "long", "phase": "trend",
           "poc": 3700, "reaction": "ok", "bars_count": 60}

    class EvilReader(dict):
        def get(self, key, default=None):
            rp._PHRASE12 = None
            rp._LEVEL_COLORS.clear()
            return super().get(key, default)

    reader = EvilReader(
        available=True,
        verdict_line="all timeframes agree long",
        validity_line="broker rejected it", rows=[row])
    assert rp._clean_reader(
        reader, anchor=3700)["available"] is False
    assert rp._phrase12("broker rejected it")
    assert LEAK not in rp._text(f"cvv {LEAK}")
    ev.STATES.clear()
    try:
        section = ev.render_evidence_section(
            ev.evidence_surface_model())
        assert "139 playbooks" in section
    finally:
        ev._restore12()


def test_huge_decimal_hairs_and_cow_frames():
    for value in (10 ** 400, Decimal("1e400"),
                  Decimal("NaN"), Decimal("Infinity")):
        assert sv._num(value) is None
        assert sw._exact(value) is None
        assert sj.exact_number(value) is None
        assert sm._fin(value) is None
        assert sp._exact(value) is None
        assert LEAK not in sj.dumps_strict({"v": value})
        assert "Infinity" not in sj.dumps_strict(
            {"v": value})
    # 1.4999999R never dresses as 1.50R.
    assert "1.50R" not in sw._fmt_r(1.4999999)
    bento = sp.build_bento_model(
        {"pnl": 10, "r_net": 1.4999999, "trades": 1,
         "wins": 1, "losses": 0}, kind="desk")
    assert "1.50R" not in bento["pnl_sub"], bento
    assert "1.4999999" in bento["pnl_sub"], bento
    bento = sp.build_bento_model(
        {"pnl": 10, "r_net": 1.5, "trades": 1,
         "wins": 1, "losses": 0}, kind="desk")
    assert "+1.50R" in bento["pnl_sub"], bento
    # CoW read-only caller frame byte-identical.
    frame = _frame()
    with pd.option_context("mode.copy_on_write", True):
        before = frame.copy(deep=True)
        before_csv = frame.to_csv().encode()
        payload = _view(frames={"M15": frame})
        assert payload["meta"]["direction"] == 1
        model = sp.build_render_model(frame, None)
        assert model
        chart = sw._chart_tf_model(frame, tf="H1")
        assert chart["bars"]
        assert frame.equals(before)
        assert frame.to_csv().encode() == before_csv
