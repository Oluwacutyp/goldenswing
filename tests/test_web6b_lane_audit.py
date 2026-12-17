"""Web round6 slice B: desk_web / signal_web / desk audit.

New shapes beyond round5: decision-count subset sums and a win
rate with no closes dressing the desk payload; a path/secret
ticker symbol and an absurd DXY; a cache render mutated
mid-flight; a forged group count (100 claimed, 1 listed)
earning TAKE; near-duplicate trades jittered in time/geometry;
secret/path free text riding symbol/playbook/verdict/reader/
fib/levels/coverage; a forged r_sequence beside a contradictory summary; coverage
contradicting the summary; a non-affine fib ladder; a chart
bar jumping 100x; a flipping frames dict splitting hub/chart;
reader rows with a forged timeframe / far POC; a stale
projection dressed as expected path.
"""
import html
import json
import re

import pandas as pd

from goldenswing.charts import desk as desk_mod
from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk import ticker_line
from goldenswing.charts.desk_web import render_desk_web

SECRET = "abc123secretvalue"


def _desk_payload(page):
    m = re.search(r'id="stats">(.*?)</span>', page, re.DOTALL)
    return json.loads(html.unescape(m.group(1)))


def _embedded(page):
    m = re.search(
        r'<script type="application/json" id="sw-model">(.*?)</script>',
        page, re.DOTALL)
    assert m, "embedded model JSON missing"
    return json.loads(m.group(1))


def _cand(i=0, r=1.0, reason="target", time=None, entry=2000.0):
    return {"bar": i, "time": time or f"2026-01-{i + 1:02d}T00:00:00+00:00",
            "entry": entry, "stop": entry - 10.0,
            "target": entry + 20.0, "atr": 5.0, "r": r,
            "reason": reason, "hold": 3}


# ---------------------------------------------------------------- desk_web

def test_desk_decision_counts_cannot_exceed_evaluated():
    # proposed+rejected+absorbed+held are decision subsets of
    # evaluated (CONFLICT_LOST is the unreported remainder):
    # 5+5+5+5 beside evaluated=10 cannot all be true, and
    # missed reviews only non-proposed decisions.
    page = render_desk_web({
        "evaluated": 10, "proposed": 5, "rejected": 5,
        "absorbed": 5, "held": 5, "participation_rate": 0.5,
        "closed": 0, "expectancy": 0.0, "win_rate": 0.0,
        "missed": 9, "justified": 0})
    assert "contradict" in page
    assert "No closed trades yet" not in page


def test_desk_win_rate_without_closes_is_not_a_fact():
    page = render_desk_web({
        "evaluated": 10, "proposed": 5, "participation_rate": 0.5,
        "closed": 0, "expectancy": 0.0, "win_rate": 1.0,
        "by_playbook": {
            "levels_h4": {"closed": 0, "expectancy": 5.0,
                          "win_rate": 1.0},
            f"token {SECRET}": {"closed": 1, "expectancy": 1.0,
                                 "win_rate": 1.0}}})
    assert "contradict" in page
    payload = _desk_payload(page)
    assert payload["win_rate"] is None
    # chart7b: contradictory stats refuse split rows whole —
    # neither table nor payload carries them as fact.
    assert payload["by_playbook"] == {}
    assert "levels_h4" not in page
    assert SECRET not in page


def test_desk_honest_stats_still_render_verdict():
    page = render_desk_web({
        "evaluated": 20, "proposed": 10, "rejected": 6,
        "absorbed": 2, "held": 2, "participation_rate": 0.5,
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "missed": 2, "justified": 3,
        "by_playbook": {"levels_h4": {
            "closed": 10, "expectancy": 0.5, "win_rate": 0.6}}},
        day="2026-12-16")
    assert "Desk expectancy +0.500R over 10 closed" in page
    assert "contradict" not in page


# ---------------------------------------------------------------- desk ticker/cache

def test_ticker_path_or_secret_symbol_and_absurd_dxy():
    line = ticker_line({
        "symbol": "../../etc/passwd", "price": 2000.0,
        "tick_state": "live", "tick_age_s": 1, "dxy": 9999999.0,
        "session": "asia"})
    assert "passwd" not in line and "9,999,999" not in line
    assert "DXY — unavailable" in line
    line = ticker_line({
        "symbol": "password123", "price": 2000.0,
        "tick_state": "live", "tick_age_s": 1, "dxy": 0.01})
    assert "password123" not in line and "DXY 0.01" not in line
    ok = ticker_line({
        "symbol": "XAU/USD", "price": 2000.0,
        "tick_state": "live", "tick_age_s": 1, "dxy": 104.25,
        "session": "london"})
    assert ok.startswith("XAU/USD 2,000.00")
    assert "DXY 104.25" in ok


def test_desk_cache_render_reads_snapshot_not_live_dict(monkeypatch):
    stats = {"pnl": 10.0, "day": "2026-12-16"}
    desk_mod._DESK_CARD_CACHE.update(fingerprint=None, png=None)

    def fake_render(arg):
        stats["pnl"] = 999.0  # concurrent mutation mid-render
        return f"pnl={arg['pnl']}".encode()

    monkeypatch.setattr(desk_mod, "render_desk_card", fake_render)
    assert desk_mod.render_desk_card_cached(stats) == b"pnl=10.0"
    # The mutated dict is a different card, never the cached one.
    assert desk_mod.render_desk_card_cached(stats) == b"pnl=999.0"
    desk_mod._DESK_CARD_CACHE.update(fingerprint=None, png=None)


# ---------------------------------------------------------------- signal verdict integrity

def test_signal_forged_group_count_cannot_earn_take():
    page = sw.build_signal_web_page({
        "symbol": "XAUUSD", "playbook": "levels_h4",
        "as_of": "2026-02-01T00:00:00+00:00", "verdict": "TAKE",
        "summary": {"n": 100, "wins": 100, "total_r": 100.0,
                    "expectancy": 1.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "target", "count": 100,
                    "total_r": 100.0, "candidates": [_cand(0)]}],
        "r_sequence": [1.0] * 100})
    emb = _embedded(page)
    assert emb["verdict"] == "HOLD"
    assert emb["candidate_count"] == 1
    assert emb["groups"][0]["count"] == 1


def test_signal_near_duplicate_jitter_is_one_trade():
    # Same setup respelled: seconds apart, entry/stop/target
    # jittered by cents — ten copies must not earn TAKE.
    cands = [_cand(0, time=f"2026-01-01T00:00:{i:02d}+00:00",
                   entry=2000.0 + i * 0.01) for i in range(10)]
    model = sw.build_signal_web_model(frames={}, candidates=cands)
    assert model["summary"]["n"] == 1
    assert model["verdict"] == "HOLD"
    # And across page groups.
    page = sw.build_signal_web_page({
        "verdict": "TAKE", "as_of": "2026-02-01T00:00:00+00:00",
        "summary": {"n": 2, "wins": 1, "total_r": 0.0,
                    "expectancy": 0.0, "win_rate": 0.5,
                    "profit_factor": 1.0},
        "groups": [
            {"code": "target", "count": 1, "total_r": 1.0,
             "candidates": [_cand(0)]},
            {"code": "stop", "count": 1, "total_r": -1.0,
             "candidates": [_cand(
                 0, r=-1.0, reason="stop",
                 time="2026-01-01T00:00:30+00:00",
                 entry=2000.01)]}]})
    emb = _embedded(page)
    assert sum(g["count"] for g in emb["groups"]) == 1


def test_signal_r_sequence_beside_contradiction_is_cleared():
    page = sw.build_signal_web_page({
        "verdict": "HOLD", "as_of": "2026-02-01T00:00:00+00:00",
        "summary": {"n": 10, "wins": 5, "total_r": 999.0,
                    "expectancy": 1.0, "win_rate": 0.5,
                    "profit_factor": 2.0},
        "groups": [], "r_sequence": [100.0] * 50})
    assert _embedded(page)["r_sequence"] == []
    # A short forged sequence beside a huge claimed book too.
    page = sw.build_signal_web_page({
        "verdict": "HOLD", "as_of": "2026-02-01T00:00:00+00:00",
        "summary": {"n": 6000, "wins": 6000, "total_r": 6000.0,
                    "expectancy": 1.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [], "r_sequence": [100.0] * 3})
    assert _embedded(page)["r_sequence"] == []


def test_signal_coverage_contradicting_summary_is_absent():
    page = sw.build_signal_web_page({
        "verdict": "HOLD", "as_of": "2026-02-01T00:00:00+00:00",
        "summary": {"n": 0, "wins": 0, "total_r": 0.0,
                    "expectancy": 0.0, "win_rate": 0.0,
                    "profit_factor": None},
        "groups": [],
        "coverage": {"sessions": [{
            "session": "asia", "candidates": 100,
            "finished": 100, "total_r": 100.0}],
            "verdict_line": "v"}})
    assert "100 candidates" not in page
    emb = _embedded(page)
    assert not emb["coverage"] or \
        emb["coverage"]["candidates"] == 0


# ---------------------------------------------------------------- signal text / geometry

def test_signal_secret_path_free_text_never_rides_page():
    page = sw.build_signal_web_page({
        "symbol": f"XAUUSD 9999 LIVE token={SECRET}",
        "playbook": "/home/owner/journal",
        "as_of": "2026-02-01T00:00:00+00:00", "verdict": "HOLD",
        "verdict_line": f"TAKE token={SECRET}",
        "reader_line": f"reader Bearer {SECRET}",
        "fib_note": f"from /home/owner/{SECRET}",
        "summary": {"n": 0, "wins": 0, "total_r": 0.0,
                    "expectancy": 0.0, "win_rate": 0.0,
                    "profit_factor": None},
        "groups": [], "h1": {"last_close": 2000.0, "atr": 5.0},
        "fib": [{"frac": 0.0, "price": 1900.0},
                {"frac": 0.236, "price": 3900.0},
                {"frac": 1.0, "price": 4000.0}],
        "session_levels": [{
            "label_high": f"token={SECRET}", "high": 2100.0,
            "label_low": "/home/owner", "low": 1900.0}],
        "expected_path": {
            "target_price": 2100.0,
            "target_label": f"token={SECRET}",
            "points": [{"price": 2050.0, "kind": "target",
                        "projected": True,
                        "ts": "2020-01-01T00:00:00+00:00"}]},
        "reader": {"available": True,
                   "verdict_line": f"reader token={SECRET}",
                   "rows": [{"tf": f"token={SECRET}",
                             "bias_word": "long",
                             "phase": "/home/owner",
                             "state": "agree", "poc": 999999.0,
                             "ote_band": [1.0, 999999.0],
                             "reaction": f"Bearer {SECRET}"}],
                   "as_of": "2026-01-01T00:00:00+00:00"},
        "coverage": {"sessions": [],
                     "verdict_line": f"cov token={SECRET}"},
        "hub": [{"tf": "H1", "available": True, "trend": "up",
                 "regime": "normal", "last_close": 2000.0,
                 "atr": 5.0,
                 "last_ts": "2020-01-01T00:00:00+00:00",
                 "bars": 10}]})
    assert SECRET not in page
    assert "/home/owner" not in page
    emb = _embedded(page)
    # Non-affine fib ladder is not a fib; stale projection and
    # far reader POC/OTE are absent; hub names its bar time.
    assert emb["fib"] == []
    assert emb["expected_path"]["target_label"] == "target"
    assert emb["reader"]["rows"] == []
    assert "2020-01-01" in page


def test_signal_chart_bar_jump_is_dropped():
    page = sw.build_signal_web_page({
        "verdict": "HOLD", "as_of": "2026-02-01T00:00:00+00:00",
        "summary": {"n": 0, "wins": 0, "total_r": 0.0,
                    "expectancy": 0.0, "win_rate": 0.0,
                    "profit_factor": None},
        "groups": [],
        "charts": {"H1": {"bars": [
            {"time": 1700000000, "open": 2000.0, "high": 2010.0,
             "low": 1990.0, "close": 2000.0, "volume": 1.0},
            {"time": 1700003600, "open": 200000.0,
             "high": 201000.0, "low": 199000.0,
             "close": 200000.0, "volume": 1.0},
            {"time": 1700007200, "open": 2005.0, "high": 2015.0,
             "low": 1995.0, "close": 2005.0, "volume": 1.0}],
            "rsi": []}}})
    bars = _embedded(page)["charts"]["H1"]["bars"]
    assert [b["close"] for b in bars] == [2000.0, 2005.0]


def _frame(close, n=60):
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame(
        {"open": close, "high": close + 5.0, "low": close - 5.0,
         "close": close, "volume": 1.0}, index=idx)


def test_signal_flipping_frames_dict_is_snapshotted():
    # Stored frames are the truth; a flipping get() inventing a
    # different frame per read must never split hub/chart/h1
    # (chart6b lying-dict rule superseded the get()-only
    # fixture: empty storage is no bars, however get() claims).
    class Flip(dict):
        def __init__(self):
            super().__init__(
                H1=_frame(2000.0), M15=_frame(2000.0),
                M30=_frame(2000.0), H4=_frame(2000.0),
                D1=_frame(2000.0))
            self.calls = {}

        def get(self, key, default=None):
            self.calls[key] = self.calls.get(key, 0) + 1
            total = sum(self.calls.values())
            return _frame(2000.0 if total % 2 else 3000.0)

    model = sw.build_signal_web_model(frames=Flip(), candidates=[])
    for hub in model["hub"]:
        if hub["tf"] in model["charts"] and hub["available"]:
            assert hub["last_close"] == \
                model["charts"][hub["tf"]]["last_close"]
    assert model["charts"]["H1"]["last_close"] == \
        model["h1"]["last_close"] == 2000.0


def test_composed_frames_candidates_to_page_take():
    frames = {tf: _frame(2000.0, n=300)
              for tf in ("H1", "M15", "M30", "H4", "D1")}
    # Daily candidates (the canonical legit shape): hourly
    # rows $1 apart are near-duplicate respellings inside the
    # chart6b dedup hour/tolerance and rightly count once.
    cands = [_cand(i, entry=2000.0 + i) for i in range(10)]
    model = sw.build_signal_web_model(
        frames=frames, candidates=cands, symbol="XAUUSD",
        playbook="levels_h4")
    assert model["verdict"] == "TAKE"
    page = sw.build_signal_web_page(model)
    emb = _embedded(page)
    assert emb["verdict"] == "TAKE"
    assert emb["summary"]["n"] == 10
    assert SECRET not in page
    assert "2026-01" in page  # hub/as-of time is named, not bare
