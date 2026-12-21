"""Reader11c intel audit: new fail-open doors past rounds 1-10.

URL-embedded / webhook / signing-key credentials and arrow,
comma, paren, slash, quadruple-encoded and zero-padded-entity
secret separators; trailing-dot symbols and gold prices under
BTC/JPY/oil symbols; unicode-digit and range horizons minting
second identities or impossible theses; a D1 aggregated from
only the morning's H1 bars; recent-sparse clocks dressed ok;
a foreign-scale tail on a gold snapshot;
epsilon swing structure; cross-clock price/ATR incoherence and
subset/shifted/extra-level copied voices minting alignment;
mixed-scale replay bars minting -389R; an FX frame scanned as
gold no_signal; epsilon-copied situation frames; credential
stems in bundle records; chart-label URL credentials.
Honest controls still pass, composed and under CoW.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence import bundle as B
from goldenswing.intelligence import charts as C
from goldenswing.intelligence import data as D
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence import relationships as R
from goldenswing.intelligence import timeframe as T
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import simulate_setup
from goldenswing.intelligence.situation import situation_from_slice

AS = pd.Timestamp("2026-01-01T10:00:00Z")
SECRET = "SECRETVALUE123456"


def frame(prices, start="2026-01-01T09:00:00Z", freq="5min"):
    idx = pd.date_range(start, periods=len(prices), freq=freq,
                        tz="UTC")
    p = np.asarray(prices, dtype=float)
    return pd.DataFrame(
        {"open": p, "high": p + 2, "low": p - 2, "close": p + 1,
         "volume": 1.0}, index=idx)


def state(tf="M5", close=3900.0, atr=2.0, swings=(), levels=(),
          as_of=AS, n_bars=100):
    last = {"H4": "2026-01-01T04:00:00Z",
            "M5": "2026-01-01T09:55:00Z"}[tf]
    return T.TimeframeState(
        symbol="XAUUSD", timeframe=tf, as_of=as_of,
        last_close_ts=pd.Timestamp(last), last_close=close,
        structure="uptrend", regime="trend", atr=atr,
        swings=swings, levels=levels, n_bars=n_bars,
        data_quality="ok")


def kinds(states):
    return [r.kind for r in
            R.explain_relationships(states).relationships]


def test_url_webhook_and_dressed_secrets_redacted():
    for txt in (f"token -> {SECRET}", f"token, {SECRET}",
                f"token({SECRET})", f"token/{SECRET}",
                f"token\\{SECRET}", f"token_{SECRET}",
                f"token%2525253d{SECRET}",
                f"token&#x003d;{SECRET}",
                f"token&#0061;{SECRET}",
                f"token&colon;{SECRET}",
                f"https://user:{SECRET}@example.com/x",
                f"postgres://u:{SECRET}@db.internal/x",
                f"signing key = {SECRET}",
                f"seed phrase = {SECRET}",
                f"encryption key: {SECRET}",
                "note GOCSPX-" + "A" * 28 + " end",
                "note xapp-1-A0" + "B" * 20 + " end",
                ("https://hooks.slack.com/services/"
                 f"T00000000/B00000000/{SECRET}XXXX"),
                "https://discord.com/api/webhooks/123456789/"
                + SECRET):
        out = D.safe_text(txt, 4000, multiline=True)
        assert out is None or SECRET not in out, txt
    assert D.safe_text("token count rose", 4000) is not None
    assert D.safe_text("gold held support", 4000) is not None


def test_trailing_dot_symbol_and_foreign_families():
    assert D.canonical_symbol("XAUUSD.") is None
    assert D.canonical_symbol("XAUUSD..m") is None
    assert D.canonical_symbol("XAUUSD.m") == "XAUUSD.m"
    for sym in ("BTCUSD", "XBTUSD", "GBPJPY", "EURJPY",
                "USOIL", "XTIUSD", "US30", "NAS100"):
        assert not D.symbol_scale_ok(sym, 3900.0), sym
    assert D.symbol_scale_ok("BTCUSD", 67000.0)
    assert D.symbol_scale_ok("GBPJPY", 195.0)
    assert D.symbol_scale_ok("XAUUSD", 3900.0)
    # A lying price type is absent, never a crash / a pass.
    assert not D.symbol_scale_ok("XAUUSD", "3900")
    assert not D.symbol_scale_ok("XAUUSD", float("nan"))


def test_unicode_and_range_horizons_one_identity():
    base = {"context_tf": "H4", "formation_tf": "M15",
            "refinement_tf": None, "trigger_tf": "M5",
            "entry_tf": "M5", "management_tf": "M15",
            "invalidation_tf": "H4,M5"}
    assert TimeframeRoleMap(
        **base, expected_horizon="٣٠m").expected_horizon == "30m"
    assert TimeframeRoleMap(
        **base, expected_horizon="30 - 120 min",
    ).expected_horizon == TimeframeRoleMap(
        **base, expected_horizon="30-120 min").expected_horizon
    assert TimeframeRoleMap(
        **base, expected_horizon="0.5-2h",
    ).expected_horizon == TimeframeRoleMap(
        **base, expected_horizon="30-120 min").expected_horizon
    for bad in ("٠m", "0-120 min", "120-30 min", "-30-60 min",
                "1-2m"):
        with pytest.raises(ValueError):
            TimeframeRoleMap(**base, expected_horizon=bad)
    # Registered free-text horizons stay as declared.
    assert P.role_map_for("qm_m5").expected_horizon == \
        "M5 scalp, 30-120 min"


def test_aggregate_edge_truncated_window_mints_no_bar():
    as_of = pd.Timestamp("2026-01-01T00:00:00Z")
    morning = frame([3900.0] * 18, start="2025-12-31T00:00:00Z",
                    freq="h")
    assert not len(D._aggregate(morning, "24h", 1440, as_of,
                                lower_minutes=60))
    late = frame([3900.0] * 18, start="2025-12-31T06:00:00Z",
                 freq="h")
    assert not len(D._aggregate(late, "24h", 1440, as_of,
                                lower_minutes=60))
    # Honest: full day, and a Friday-style day missing only the
    # last three H1 bars after the close, still aggregate.
    full = frame([3900.0] * 24, start="2025-12-31T00:00:00Z",
                 freq="h")
    assert len(D._aggregate(full, "24h", 1440, as_of,
                            lower_minutes=60)) == 1
    friday = frame([3900.0] * 21, start="2025-12-31T00:00:00Z",
                   freq="h")
    assert len(D._aggregate(friday, "24h", 1440, as_of,
                            lower_minutes=60)) == 1


def test_recent_sparse_clock_is_gap_not_ok():
    dense = pd.date_range("2025-12-31T00:00:00Z", periods=200,
                          freq="5min", tz="UTC")
    recent = pd.date_range("2026-01-01T00:00:00Z", periods=10,
                           freq="h", tz="UTC")
    idx = dense.append(recent)
    b = 3900 + np.sin(np.arange(len(idx)) / 5)
    f = pd.DataFrame({"open": b, "high": b + 1, "low": b - 1,
                      "close": b + 0.5, "volume": 1.0}, index=idx)
    assert D.grid_defects(f, "M5") > 0
    snap = T.get_timeframe_snapshot(
        "XAUUSD", "M5", pd.Timestamp("2026-01-01T09:10:00Z"),
        frames={"M5": f})
    assert snap.data_quality == "gap"
    # Honest dense clock with one daily-break gap stays clean.
    idx2 = pd.date_range(end="2026-01-01T09:55:00Z", periods=100,
                         freq="5min", tz="UTC")
    b2 = 3900 + np.sin(np.arange(100) / 5)
    f2 = pd.DataFrame({"open": b2, "high": b2 + 1, "low": b2 - 1,
                       "close": b2 + 0.5, "volume": 1.0},
                      index=idx2)
    assert D.grid_defects(f2, "M5") == 0


def test_foreign_tail_snapshot_is_gap():
    prices = [3900.0] * 97 + [10.0, 10.0, 10.0]
    f = frame(prices, start="2026-01-01T01:40:00Z")
    snap = T.get_timeframe_snapshot("XAUUSD", "M5", AS,
                                    frames={"M5": f})
    assert snap.data_quality == "gap"


def test_epsilon_swing_structure_is_not_a_trend():
    sw = [
        {"ts": pd.Timestamp("2026-01-01T08:00:00Z"),
         "price": 3910.0 + 1e-9, "kind": "high"},
        {"ts": pd.Timestamp("2026-01-01T07:00:00Z"),
         "price": 3910.0, "kind": "high"},
        {"ts": pd.Timestamp("2026-01-01T08:00:00Z"),
         "price": 3890.0 + 1e-9, "kind": "low"},
        {"ts": pd.Timestamp("2026-01-01T07:00:00Z"),
         "price": 3890.0, "kind": "low"}]
    assert T._structure(frame([3900.0] * 30), sw) == "range"
    real = [{**s, "price": s["price"] + (5 if i % 2 == 0 else 0)}
            for i, s in enumerate(sw)]
    assert T._structure(frame([3900.0] * 30), real) == "uptrend"


def test_cross_clock_incoherence_mints_no_alignment():
    assert kinds({"H4": state("H4", 3900.0),
                  "M5": state("M5", 2500.0)}) == \
        ["stale_or_missing"]
    assert kinds({"H4": state("H4", 3900.0, atr=0.01),
                  "M5": state("M5", 3900.0, atr=500.0)}) == \
        ["stale_or_missing"]
    # Honest neighbouring reads still align.
    assert kinds({"H4": state("H4", 3900.0, atr=8.0, n_bars=90),
                  "M5": state("M5", 3905.0, atr=2.0)}) == \
        ["sequence"]


def test_copied_voice_escapes_mint_no_alignment():
    sw = ({"ts": pd.Timestamp("2025-12-31T12:00:00Z"),
           "price": 3910.0, "kind": "high"},
          {"ts": pd.Timestamp("2025-12-31T08:00:00Z"),
           "price": 3890.0, "kind": "low"})
    lv = ({"ts": pd.Timestamp("2025-12-31T12:00:00Z"),
           "price": 3910.0, "kind": "resistance"},)
    variants = (
        tuple({**s, "price": s["price"] + 0.01} for s in sw),
        tuple({**s, "ts": s["ts"] + pd.Timedelta(minutes=5)}
              for s in sw),
    )
    for var in variants:
        assert kinds({"H4": state("H4", swings=sw),
                      "M5": state("M5", swings=var)}) == \
            ["stale_or_missing"], var
    assert kinds({"H4": state("H4", swings=sw),
                  "M5": state("M5", swings=sw, levels=lv)}) == \
        ["stale_or_missing"]
    # A subset copy: the lower clock's pivots are two of the
    # higher clock's three, verbatim.
    sw3 = sw + ({"ts": pd.Timestamp("2025-12-31T00:00:00Z"),
                 "price": 3920.0, "kind": "high"},)
    assert kinds({"H4": state("H4", swings=sw3),
                  "M5": state("M5", swings=sw)}) == \
        ["stale_or_missing"]
    # Genuinely different pivots still align.
    diff = tuple({**s, "price": s["price"] + 3} for s in sw)
    assert kinds({"H4": state("H4", swings=sw, n_bars=90),
                  "M5": state("M5", swings=diff)}) == ["sequence"]


def test_multi_instant_splice_not_one_explanation():
    later = AS + pd.Timedelta(days=30)
    states = {
        "H4": state("H4", 3900.0, atr=8.0, n_bars=90),
        "M5": state("M5", 3905.0),
        "M15": T.TimeframeState(
            symbol="XAUUSD", timeframe="M15", as_of=later,
            last_close_ts=later - pd.Timedelta(minutes=15),
            last_close=3905.0, structure="uptrend",
            regime="trend", atr=3.0, n_bars=80,
            data_quality="ok"),
    }
    # M15 (later) -> M5 (earlier) is incoherent; the H4->M5
    # sequence at AS stands alone, nothing is spliced.
    rels = R.explain_relationships(states).relationships
    assert all(r.timestamp == AS for r in rels)
    assert "alignment" not in [r.kind for r in rels]


def test_mixed_scale_replay_mints_no_outcome():
    setup = Setup(
        setup_id="s1", playbook="qm_m5", playbook_version="v1",
        direction=1, entry=3900.0, stop=3890.0,
        targets=[3920.0], role_map=P.role_map_for("qm_m5"),
        formed_ts=pd.Timestamp("2026-01-01T09:00:00Z"))
    mixed = frame([3905, 3905, 10, 3925, 3925, 3925, 3925,
                   3925, 3925, 3925, 3925, 3925])
    with pytest.raises(ValueError):
        simulate_setup(setup, AS, {"M5": mixed},
                       forward=frame([3925],
                                     "2026-01-01T10:00:00Z"))
    honest = frame([3905, 3899, 3910, 3925, 3925, 3925, 3925,
                    3925, 3925, 3925, 3925, 3925])
    out = simulate_setup(setup, AS, {"M5": honest},
                         forward=frame([3925],
                                       "2026-01-01T10:00:00Z"))
    assert out.exit == "target" and out.r_net == 2.5


def test_foreign_frame_playbook_is_error_not_no_signal():
    idx = pd.date_range(end="2026-01-01T09:55:00Z", periods=200,
                        freq="5min", tz="UTC")
    b = 1.08 + np.sin(np.arange(200) / 10) * 0.01
    fx = pd.DataFrame({"open": b, "high": b + 0.001,
                       "low": b - 0.001, "close": b,
                       "volume": 1.0}, index=idx)
    frames = {tf: fx for tf in D.NINE_TFS}
    result = P.evaluate_playbook("qm_m5", frames, {}, AS)
    assert result.status in ("error", "blocked")
    assert result.setup is None


def test_epsilon_copied_situation_frames_gap():
    idx = pd.date_range(end="2026-01-01T04:00:00Z", periods=60,
                        freq="4h", tz="UTC")
    b = 3900 + np.sin(np.arange(60) / 5)
    h4 = pd.DataFrame({"open": b, "high": b + 1, "low": b - 1,
                       "close": b + 0.5, "volume": 1.0}, index=idx)
    per_tf = situation_from_slice(
        {}, {"H4": h4, "H2": h4 + 1e-9}, AS)["per_tf"]
    assert per_tf["H4"]["data_quality"] == "gap"
    assert per_tf["H2"]["data_quality"] == "gap"
    honest = situation_from_slice({}, {"H4": h4}, AS)["per_tf"]
    assert honest["H4"]["data_quality"] == "ok"


def test_bundle_record_and_chart_label_credentials():
    for key in ("signing_key", "seed_phrase", "mnemonic",
                "passphrase", "webhook_secret", "csrf_token"):
        assert B._clean_record_value({key: SECRET}) is None, key
    assert B._clean_record_value({"note": "gold held"}) == \
        {"note": "gold held"}
    for label in (f"https://user:{SECRET}@example.com",
                  "GOCSPX-" + "A" * 28,
                  f"token->{SECRET}", f"token,{SECRET}"):
        assert SECRET not in C._scrub_claims(label), label


def test_dropped_closed_junk_asof_poisons_not_cleans():
    f = frame([3900.0] * 12)
    _dropped, corrupt = D.dropped_closed(f, f, "M5", "junk")
    assert corrupt > 0
    _dropped, corrupt = D.dropped_closed(f, f, "M5", AS)
    assert corrupt == 0


def test_composed_cow_honest_path_unchanged():
    with pd.option_context("mode.copy_on_write", True):
        idx = pd.date_range(end="2026-01-01T09:55:00Z",
                            periods=120, freq="5min", tz="UTC")
        b = 3900 + np.sin(np.arange(120) / 6) * 5 + \
            np.arange(120) * 0.05
        f = pd.DataFrame({"open": b, "high": b + 1.5,
                          "low": b - 1.5, "close": b + 0.5,
                          "volume": 1.0}, index=idx)
        before = f.copy(deep=True)
        snap = T.get_timeframe_snapshot("XAUUSD", "M5", AS,
                                        frames={"M5": f})
        assert snap.data_quality == "ok"
        assert f.equals(before)
        sit = situation_from_slice({}, {"M5": f}, AS)
        assert sit["per_tf"]["M5"]["data_quality"] == "ok"
        assert f.equals(before)
        # Mutating a returned sound copy never rewrites input.
        sound = D.sound_bars(f)
        sound.iloc[0, 0] = 1.0
        assert f.equals(before)
