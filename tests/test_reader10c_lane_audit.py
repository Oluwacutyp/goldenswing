"""Reader10c intel audit: new fail-open doors past rounds 1-9.

Dotted/slash/tab/is-dressed secret keys, hex-entity and
triple-encoded separators, new provider token shapes, dotted
record shadow/credential keys, tab-glued chart claims, foreign-
scale / epsilon / claim-symbol timeframe states, epsilon-copied
swing/level voices in relationships, foreign-scale replay bars
minting a simulated stop, and a bundle setup at a foreign scale
for its symbol.  Honest controls still pass.
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence import bundle as B
from goldenswing.intelligence import charts as C
from goldenswing.intelligence import data as D
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence import relationships as R
from goldenswing.intelligence import timeframe as T
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import simulate_setup

AS = pd.Timestamp("2026-01-01T10:00:00Z")
RM = P.role_map_for("qm_m5")
SECRET = "ABCDEFGH12345678abcdefgh"


def state(tf="M5", **kw):
    last = {"H4": "2026-01-01T04:00:00Z",
            "M5": "2026-01-01T09:55:00Z"}[tf]
    d = {"symbol": "XAUUSD", "timeframe": tf, "as_of": AS,
         "last_close_ts": pd.Timestamp(last), "last_close": 3900.0,
         "structure": "uptrend", "regime": "trend", "atr": 2.0,
         "n_bars": 100, "data_quality": "ok"}
    d.update(kw)
    return T.TimeframeState(**d)


def mksetup(**kw):
    d = {"setup_id": "s1", "playbook": "qm_m5",
         "playbook_version": "v1", "direction": 1, "entry": 3900.0,
         "stop": 3890.0, "targets": [3920.0], "role_map": RM,
         "formed_ts": AS}
    d.update(kw)
    return Setup(**d)


def test_dressed_secret_keys_and_provider_shapes_redacted():
    for txt in (f"api.key={SECRET}", f"api/key: {SECRET}",
                f"tok.en={SECRET}", f"pass.word={SECRET}",
                f"token&#x3d;{SECRET}", f"&#x74;oken={SECRET}",
                f"token%25253d{SECRET}", f"password is {SECRET}",
                f"token - {SECRET}", f"token\t{SECRET}",
                f"pass word={SECRET}", f"8earer {SECRET}"):
        out = D.safe_text(txt, 4000, multiline=True)
        assert out is None or SECRET not in out, txt
    for bare in ("sk_live_" + "A" * 24, "rk_live_" + "A" * 24,
                 "whsec_" + "A" * 24, "hf_" + "A" * 24,
                 "npm_" + "A" * 24, "xai-" + "A" * 24,
                 "gsk_" + "A" * 24, "dop_v1_" + "a" * 32):
        out = D.safe_text(f"note {bare} end", 4000)
        assert out is None or bare not in out, bare[:12]
    assert D.safe_text("token count rose", 4000) is not None
    assert D.safe_text("gold held support", 4000) is not None


def test_dotted_record_keys_are_one_identity():
    for rec in ({"api.key": SECRET}, {"tok.en": SECRET},
                {"pass.word": SECRET},
                {"confidence": 0.5, "con.fidence": 0.99},
                {"confidence": 0.5, "con/fidence": 0.99},
                ):
        assert B._clean_record_value(rec) is None, rec
    for rec in ({"relationships": [], "plain.language": "x"},
                {"relat.ionships": [], "plain_language": "x"}):
        with pytest.raises(ValueError):
            B._plain_relationships(B._clean_record_value(rec))
    assert B._clean_record_value({"confidence": 0.5}) == {
        "confidence": 0.5}
    assert D.fold_key("con.fidence") == D.fold_key("confidence")


def test_tab_glued_chart_claims_and_secrets_scrubbed():
    for txt in (f"token\t{SECRET}", "take\tnow", "live\tnow",
                f"sk_live_{'A' * 24}"):
        out = C._scrub_claims(txt)
        assert SECRET not in out and "take" not in out.lower() \
            and "live" not in out.lower(), (txt, out)
    assert "support" in C._scrub_claims("gold\theld support")


def test_foreign_scale_epsilon_claim_states_ground_nothing():
    for kw in ({"symbol": "EURUSD"}, {"last_close": 67000.0},
               {"last_close": 1.08, "atr": 0.001},
               {"last_close": 1e-9, "atr": 1e-10},
               {"atr": 1e-12}, {"symbol": "TAKE"},
               {"symbol": "xauusd"}, {"n_bars": 100_000_000},
               {"swings": ({"ts": pd.Timestamp(
                   "2000-01-03T00:00:00Z"), "price": 3800.0,
                   "kind": "high"},)}):
        st = state(**kw)
        assert not T.state_claim_ok(st), kw
        with pytest.raises(ValueError):
            st.summary()
    assert T.state_claim_ok(state())
    assert "uptrend" in state().summary()
    # Snapshot of gold bars under a claim/FX symbol is no ok read.
    idx = pd.date_range(end="2026-01-01T09:55:00Z", periods=60,
                        freq="5min", tz="UTC")
    c = 3900.0 + np.arange(60)
    frame = pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                          "close": c + 0.5, "volume": 1.0},
                         index=idx)
    with pytest.raises(ValueError):
        T.get_timeframe_snapshot("TAKE", "M5", AS, {"M5": frame})
    fx = T.get_timeframe_snapshot("EURUSD", "M5", AS, {"M5": frame})
    assert fx.data_quality != "ok"
    ok = T.get_timeframe_snapshot("xauusd", "M5", AS, {"M5": frame})
    assert ok.symbol == "XAUUSD" and ok.data_quality == "ok"


def test_epsilon_copied_voices_mint_no_alignment():
    swing = lambda p: ({"ts": pd.Timestamp("2025-12-31T20:00:00Z"),
                        "price": p, "kind": "high"},)
    h4 = state("H4", swings=swing(3950.0))
    m5 = state("M5", swings=swing(3950.0000001))
    kinds = [r.kind for r in
             R.explain_relationships({"H4": h4, "M5": m5}).relationships]
    assert "alignment" not in kinds and "sequence" not in kinds
    level = lambda p: ({"ts": pd.Timestamp("2025-12-31T20:00:00Z"),
                        "price": p, "kind": "support"},)
    h4 = state("H4", levels=level(3800.0))
    m5 = state("M5", levels=level(3800.0000001))
    kinds = [r.kind for r in
             R.explain_relationships({"H4": h4, "M5": m5}).relationships]
    assert "alignment" not in kinds and "sequence" not in kinds
    # Genuine distinct reads still align.
    kinds = [r.kind for r in R.explain_relationships(
        {"H4": state("H4"), "M5": state("M5")}).relationships]
    assert "sequence" in kinds


def test_foreign_scale_replay_mints_no_outcome():
    idx = pd.date_range(AS, periods=20, freq="5min", tz="UTC")
    fx = pd.DataFrame({"open": 1.08, "high": 1.09, "low": 1.07,
                       "close": 1.08, "volume": 1.0}, index=idx)
    with pytest.raises(ValueError, match="scale"):
        simulate_setup(mksetup(), AS, {"M5": fx.iloc[:0]},
                       forward=fx)
    gold = fx.assign(open=3900.0, high=3902.0, low=3899.0,
                     close=3900.0)
    eps = mksetup(direction=-1, entry=0.00039, stop=0.00040,
                  targets=[0.00038])
    with pytest.raises(ValueError, match="scale"):
        simulate_setup(eps, AS, {"M5": gold.iloc[:0]},
                       forward=gold)
    out = simulate_setup(mksetup(), AS, {"M5": gold.iloc[:0]},
                         forward=gold)
    assert out.filled or out.exit == "expired"


def test_bundle_setup_foreign_scale_for_symbol_refused():
    def bundle(setup):
        return B.Bundle(
            symbol="XAUUSD", as_of=AS, feed_snapshot_id="f",
            charts={}, thesis=B.Thesis("a", "b", "c", "d"),
            role_map=RM, strategy_version="v", setup=setup,
            relationships=SimpleNamespace(as_dict=lambda: {"x": 1}),
            states={}, frames={},
            outcome=B.SimulatedOutcome(
                False, None, None, "expired", None, None, None),
            setups=[])
    with pytest.raises(ValueError):
        bundle(mksetup(entry=1.08, stop=1.07, targets=[1.10]))
    with pytest.raises(ValueError):
        bundle(mksetup(entry=67000.0, stop=66900.0,
                       targets=[67200.0]))
    assert bundle(mksetup()).run_record()["symbol"] == "XAUUSD"
