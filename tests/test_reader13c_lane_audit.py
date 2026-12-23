"""Reader13c intel audit: new fail-open doors past rounds 1-12.

Secret tails (a second credential chunk after the redacted
value, grouped chunks, a passphrase tail), possessive/affix
plain phrases ("the token's value is ...", "token-value:",
"password hint is ...", "token (the real one) is ...");
broker-prefix affix twins (mEURUSD), inverse pairs (USDXAU,
USDEUR) and currency-denominated gold (XAUJPY) plus
SILVER/DXY/VIX/NGAS/FR40/HK50/AUS200/BNB minting ok
snapshot/chart reads at gold scale; plain-phrase dissent (a
stale_or_missing kind whose description/plain_language claims
alignment, an alignment whose text claims conflict); foreign
candles filed in a gold bundle chart.  Honest fields
(session_*/pin_bar/token_count/fencing_token/sweep_index/
planned_targets/margin_*/currency_*/stop_loss/<redacted>)
and all 139 playbook names survive; composed under CoW.
Saturday gold frames remain a residual (no market calendar
in this package; live/market_hours is another layer).
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.intelligence import bundle as B
from goldenswing.intelligence import charts as C
from goldenswing.intelligence import data as D
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence import relationships as R
from goldenswing.intelligence import timeframe as T
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import SimulatedOutcome
from goldenswing.intelligence.situation import situation_from_slice

AS = pd.Timestamp("2026-01-01T10:00:00Z")
SECRET = "Zx9Qw8Er7Ty6Ui5Op4As3Df2Gh1Jk"
RM = P.role_map_for("qm_m5")


def frame(prices, start="2026-01-01T05:00:00Z", freq="5min"):
    idx = pd.date_range(start, periods=len(prices), freq=freq,
                        tz="UTC")
    p = np.asarray(prices, dtype=float)
    return pd.DataFrame(
        {"open": p, "high": p + 2, "low": p - 2,
         "close": p + 1, "volume": 1.0}, index=idx)


BASE = [3900.0 + i * 0.5 for i in range(60)]


def test_secret_tails_and_plain_phrases_redacted():
    for txt in (
            f"token = {SECRET} {SECRET}",
            f"password is correct horse {SECRET}",
            f"the password is {SECRET} and also {SECRET}",
            f"api key: {SECRET[:8]} {SECRET[8:16]} {SECRET[16:]}",
            f"Bearer {SECRET} {SECRET}",
            f"the token's value is {SECRET}",
            f"token's value: {SECRET}",
            f"token-value: {SECRET}",
            f"password hint is {SECRET}",
            f"secret answer: {SECRET}",
            f"token (the real one) is {SECRET}"):
        out = D.redact_secrets(txt)
        assert SECRET not in out, txt
        assert SECRET[8:16] not in out, txt
        safe = D.safe_text(txt, 4000)
        assert safe is None or SECRET not in safe, txt
    # Honest prose after a redaction keeps its plain words.
    out = D.redact_secrets(f"token = {SECRET} market rose today")
    assert "market rose today" in out


def test_honest_fields_survive_text_and_record():
    for txt in (
            "token_count=987654", "token_count: 987654",
            "fencing_token: 42", "fencing_token=42",
            "session_open: 3900", "session_high=3910",
            "session_low=3890", "session_close=3905",
            "pin_bar: true", "sweep_index=7",
            "planned_targets=[3950]", "margin_level=250.5",
            "margin_free=1000", "currency_pair=XAUUSD",
            "currency=USD", "stop_loss=3890.5",
            "take_profit=3920", "password_length=12",
            "cookie_count=3", "secret_question=pet",
            "auth_method=totp", "note=<redacted>",
            "token_count_total=99"):
        assert D.redact_secrets(txt) == txt, txt
    for key, val in (
            ("session_open", 3900.0), ("session_high", 3910.0),
            ("token_count", 12345), ("token_count_total", 99),
            ("fencing_token", 42), ("pin_bar", True),
            ("sweep_index", 7), ("planned_targets", [3950.0]),
            ("margin_level", 250.0), ("margin_free", 1000.0),
            ("currency_pair", "XAUUSD"), ("currency", "USD"),
            ("stop_loss", 3890.0), ("password_length", 12),
            ("cookie_count", 3), ("auth_method", "totp"),
            ("note", "<redacted>")):
        assert B._clean_record_value({key: val}) == {key: val}, key
    # A credential-shaped value under an honest key is still
    # a credential, never sheltered by the field name.
    assert B._clean_record_value({"token_count": SECRET}) is None
    assert B._clean_record_value(
        {"fencing_token": SECRET}) is None
    assert SECRET not in D.redact_secrets(
        f"token_count={SECRET}")
    assert B._clean_record_value({"session_id": SECRET}) is None
    assert B._clean_record_value({"token": SECRET}) is None
    # All 139 registered names still derive a role map.
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert isinstance(P.role_map_for(name), TimeframeRoleMap)


def test_affix_inverse_currency_foreign_symbols():
    for sym in ("mEURUSD", "USDXAU", "EURXAU", "USDEUR",
                "USDGBP", "USDBTC", "USDXAG", "XAUJPY",
                "SILVER", "PLATINUM", "PALLADIUM", "DXY",
                "USDX", "VIX", "US10Y", "NGAS", "DE30",
                "FR40", "HK50", "AUS200", "BNBUSD"):
        assert not D.symbol_scale_ok(sym, 3900.0), sym
        snap = T.get_timeframe_snapshot(
            sym, "M5", AS, frames={"M5": frame(BASE)})
        assert snap.data_quality == "gap", sym
    # Honest scales for the same families still pass.
    assert D.symbol_scale_ok("XAUJPY", 610000.0)
    assert D.symbol_scale_ok("USDXAU", 0.000256)
    assert D.symbol_scale_ok("mEURUSD", 1.08)
    assert D.symbol_scale_ok("mXAUUSD", 3900.0)
    assert D.symbol_scale_ok("SILVER", 48.0)
    assert D.symbol_scale_ok("DXY", 98.0)
    assert D.symbol_scale_ok("XAUUSD", 3900.0)
    assert D.symbol_scale_ok("XAUEUR", 3350.0)
    honest_state = T.get_timeframe_snapshot(
        "XAUUSD", "M5", AS, frames={"M5": frame(BASE)})
    for sym in ("mEURUSD", "USDXAU", "SILVER", "DXY"):
        spec = C.build_chart_spec(
            sym, "M5", AS, frame(BASE), honest_state, [])
        assert spec.stale and not spec.candles, sym


def _rel(kind, desc, conf=0.5):
    return R.Relationship(
        kind=kind, from_tf="H4", to_tf="M5", description=desc,
        evidence="H4/M5 reads", confidence=conf, timestamp=AS)


def test_plain_phrase_dissent_refused():
    with pytest.raises(ValueError):
        _rel("stale_or_missing",
             "H4 and M5 are aligned, both uptrend — take it")
    with pytest.raises(ValueError):
        _rel("alignment",
             "H4 and M5 conflict: a genuine conflict", 0.8)
    with pytest.raises(ValueError):
        _rel("alignment",
             "read is stale/missing — no relationship "
             "is claimed from an absent read", 0.8)
    with pytest.raises(ValueError):
        R.RelationshipExplanation(
            relationships=[_rel(
                "stale_or_missing",
                "H4 or M5 read is stale/missing/unclear — no "
                "relationship is claimed from an absent read")],
            plain_language="H4 and M5 are aligned, both uptrend")
    # Generated honest phrasing (incl. negations) still passes.
    assert _rel("alignment",
                "M5 agrees with H4: both ranging — no "
                "disagreement to name", 0.8)
    assert _rel("range_test",
                "M5 is uptrend inside the H4 range — testing "
                "the range, not yet a breakout and not a "
                "conflict", 0.6)
    assert _rel("reversal_attempt",
                "M5 is downtrending against the H4 uptrend — "
                "a reversal attempt or a deeper pullback", 0.6)


def _bundle(**kw):
    setup = Setup(
        setup_id="s1", playbook="qm_m5", playbook_version="v1",
        direction=1, entry=3900.0, stop=3890.0,
        targets=[3920.0], role_map=RM,
        formed_ts=AS - pd.Timedelta(minutes=30))
    args = {"symbol": "XAUUSD", "as_of": AS,
            "feed_snapshot_id": "f", "charts": {},
            "thesis": B.Thesis("a", "b", "c", "d"),
            "role_map": RM, "strategy_version": "v",
            "setup": setup,
            "relationships": SimpleNamespace(
                as_dict=lambda: {"x": 1}),
            "states": {}, "frames": {},
            "outcome": SimulatedOutcome(
                False, None, None, "expired", None, None, None),
            "setups": []}
    args.update(kw)
    return B.Bundle(**args)


def test_bundle_foreign_chart_and_generator_dress():
    assert _bundle().run_record()
    # FX-scale candles filed as the gold bundle's chart.
    idx = pd.date_range(end="2026-01-01T09:55:00Z", periods=60,
                        freq="5min", tz="UTC")
    candles = [{"ts": ts.isoformat(), "open": 1.08,
                "high": 1.081, "low": 1.079, "close": 1.08,
                "volume": 1.0} for ts in idx]
    spec = C.ChartSpec(timeframe="M5", as_of=AS, candles=candles)
    with pytest.raises(ValueError):
        _bundle(charts={"M5": spec})
    gold = [dict(c, open=3900.0, high=3902.0, low=3898.0,
                 close=3901.0) for c in candles]
    assert _bundle(charts={"M5": C.ChartSpec(
        timeframe="M5", as_of=AS, candles=gold)}).run_record()
    # Generator dress is absent, never silently emptied.
    with pytest.raises(ValueError):
        _bundle(setups=(x for x in []))
    with pytest.raises(ValueError):
        _bundle(charts=(x for x in []))
    # Huge-int record values are absent, never wrapped.
    assert B._clean_record_value({"n": 10 ** 400}) is None


def test_composed_cow_honest_path_unchanged():
    with pd.option_context("mode.copy_on_write", True):
        idx = pd.date_range(end="2026-01-01T09:55:00Z",
                            periods=120, freq="5min", tz="UTC")
        b = 3900 + np.sin(np.arange(120) / 6) * 5 + \
            np.arange(120) * 0.05
        f = pd.DataFrame(
            {"open": b, "high": b + 1.5, "low": b - 1.5,
             "close": b + 0.5, "volume": 1.0}, index=idx)
        before = f.copy(deep=True)
        snap = T.get_timeframe_snapshot(
            "XAUUSD", "M5", AS, frames={"M5": f})
        assert snap.data_quality == "ok"
        sit = situation_from_slice({}, {"M5": f}, AS)
        assert sit["per_tf"]["M5"]["data_quality"] == "ok"
        spec = C.build_chart_spec("XAUUSD", "M5", AS, f, snap, [])
        assert spec.candles and not spec.stale
        assert _bundle(frames={"M5": frame(BASE)},
                       charts={"M5": spec}).run_record()
        assert f.equals(before)
