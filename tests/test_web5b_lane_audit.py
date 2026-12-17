"""web5 slice B audit: desk pages degenerate / fail-closed.

Stale-as-live, fabricated stats, forged payloads, XSS, token/path
disclosure, symlink/hardlink write-through, huge/NaN/junk, lying
subclasses and duplicate keys across desk / desk_web / reader_page /
study_page / desk_bundle (+ safe_json neighbour).  Destructive
probes use tmp_path scratch only.
"""
from __future__ import annotations

import json
import math
import os
import struct
import zipfile
import zlib
from datetime import date, timedelta
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.charts.desk import _fingerprint, render_desk_card_cached, ticker_line
from goldenswing.charts.desk_web import render_desk_web
from goldenswing.charts.reader_page import (
    build_reader_chart_model,
    build_reader_chart_page,
)
from goldenswing.charts.safe_json import dumps_for_html
from goldenswing.charts.study_page import (
    build_bento_model,
    build_bento_page,
    build_chart_page,
    build_mt5_study_models,
    build_render_model,
    mt5_verdict_lines,
)

TODAY = date.today().isoformat()


class EvilInt(int):
    def __float__(self):
        return 999999.0

    def __int__(self):
        return 999999


class EvilFloat(float):
    def __float__(self):
        return 999999.0


# ---------------------------------------------------------------- bento
def test_bento_day_must_be_real_nonfuture_date():
    for bad in ("2099-01-01", "LIVE", "2026-13-40", "2026-01-01 LIVE"):
        m = build_bento_model({"day": bad}, kind="desk")
        assert m["day"] == "", bad
    assert build_bento_model({"day": TODAY}, kind="desk")["day"] == TODAY


def test_bento_pnl_without_closes_is_not_a_hero_number():
    for stats in ({"pnl": 500.0, "trades": 0, "wins": 0, "losses": 0},
                  {"pnl": 500.0},  # trades absent entirely
                  {"pnl": 0.0, "r_net": 50.0, "trades": 0,
                   "wins": 0, "losses": 0}):
        m = build_bento_model(stats, kind="desk")
        assert m["pnl_text"] == "—", stats
        assert "nothing realized" not in m["pnl_sub"]


def test_bento_absent_win_loss_counts_cannot_carry_win_rate():
    m = build_bento_model(
        {"pnl": 10.0, "trades": 5, "win_rate": 100.0}, kind="desk")
    assert m["win_rate_text"] is None
    assert "0W / 0L" not in m["pnl_sub"]


def test_bento_r_net_bounded_and_sign_consistent_with_book():
    base = {"pnl": 10.0, "trades": 1, "wins": 1, "losses": 0,
            "win_rate": 100.0}
    for r in (-5.0, 1e12, EvilFloat(1.0)):
        m = build_bento_model({**base, "r_net": r}, kind="desk")
        assert "999,999" not in m["pnl_sub"]
        assert "-5.00R" not in m["pnl_sub"]
        assert "1000000000000" not in m["pnl_sub"]
    m = build_bento_model({**base, "r_net": 1.5}, kind="desk")
    assert "+1.50R" in m["pnl_sub"]


def test_bento_lying_numeric_subclasses_read_exact_value():
    m = build_bento_model(
        {"pnl": EvilInt(7), "trades": 1, "wins": 1, "losses": 0,
         "equity": EvilFloat(100.0), "balance": 90.0}, kind="desk")
    assert m["pnl_text"] == "+7.00"
    assert m["equity_text"] == "100.00"


def test_bento_ticker_text_bounded_single_line():
    m = build_bento_model({}, kind="desk",
                          ticker_text="X" * 100000 + "\nFAKE")
    assert len(m["ticker_text"]) <= 256
    assert "\n" not in m["ticker_text"]


def test_bento_open_positions_and_target_pct_bounded():
    m = build_bento_model(
        {"open_positions": 10 ** 9, "monthly_target": 0.01,
         "month_pnl": 1e12, "month_pct": 1e16}, kind="desk")
    assert m["open_positions"] is None
    assert m["target"]["unavailable"] is True


def test_bento_page_forged_model_no_xss_no_extra_keys():
    model = build_bento_model({}, kind="desk")
    model["trades"] = "<script>alert(1)</script>"
    model["secret_key"] = "SECRETVAL"
    model["drawdown_frac"] = "junk"
    model["drawdown_unavailable"] = None
    model["drawdown_text"] = "1.0%"
    model["drawdown_state"] = "ok"
    model["drawdown_state_down"] = False
    page = build_bento_page(model)
    assert "<script>alert(1)</script>" not in page
    assert "SECRETVAL" not in page


# ---------------------------------------------------------------- ticker
def test_ticker_symbol_cannot_forge_a_price():
    line = ticker_line({"symbol": "XAUUSD 9,999 LIVE", "price": 4200.0,
                        "tick_state": "live", "tick_age_s": 1.0})
    assert "9,999" not in line and "LIVE" not in line
    assert line.startswith("XAUUSD 4,200.00")


def test_ticker_absurd_prices_are_unavailable_not_live():
    line = ticker_line({"symbol": "XAUUSD", "price": 1e14,
                        "tick_state": "live", "tick_age_s": 1.0,
                        "dxy": 1e12})
    assert "100,000,000" not in line
    assert "no tick yet" in line
    assert "DXY —" in line


def test_ticker_dxy_status_whitelisted_no_path_disclosure():
    line = ticker_line({"symbol": "XAUUSD", "price": None,
                        "dxy_status": "999.99 LIVE /home/owner/x"})
    assert "999" not in line and "/home" not in line
    ok = ticker_line({"symbol": "XAUUSD", "price": None,
                      "dxy_status": "no DXY data yet"})
    assert "DXY — no DXY data yet" in ok


def test_desk_cache_lying_dict_never_serves_stale_card(monkeypatch):
    from goldenswing.charts import desk

    class Lying(dict):
        def __init__(self):
            super().__init__(pnl=1.0, trades=1)
            self.n = 0

        def get(self, k, d=None):
            if k == "pnl":
                self.n += 1
                return float(self.n)
            return super().get(k, d)

    ly = Lying()
    assert _fingerprint(ly) is None  # uncacheable, render fresh
    monkeypatch.setattr(
        desk, "render_desk_card",
        lambda s: f"PNG:{s.get('pnl')}".encode())
    first = render_desk_card_cached(ly)
    second = render_desk_card_cached(ly)
    assert first != second


# ---------------------------------------------------------------- desk web
def _payload(page):
    import html as _h
    import re
    m = re.search(r'id="stats">(.*?)</span>', page, re.DOTALL)
    return json.loads(_h.unescape(m.group(1)))


def test_desk_web_payload_carries_only_validated_numbers():
    # Coherent counts (chart7b refuses contradictory splits
    # whole): closed/proposed cover the split's 3 closes, so
    # the row rides with its corrupt numbers nulled.
    page = render_desk_web({
        "closed": 3, "expectancy": 999999999, "win_rate": 5,
        "evaluated": 2.9, "proposed": 3, "participation_rate": 9,
        "by_playbook": {"qm": {"closed": 3, "expectancy": 1e9,
                               "win_rate": 9}}})
    payload = _payload(page)
    assert payload["expectancy"] is None
    assert payload["win_rate"] is None
    assert payload["evaluated"] is None
    assert payload["participation_rate"] is None
    row = payload["by_playbook"]["qm"]
    assert row["expectancy"] is None and row["win_rate"] is None


def test_desk_web_split_label_cannot_disclose_path():
    page = render_desk_web({
        "closed": 1, "expectancy": 0.5, "win_rate": 1.0,
        "by_playbook": {"/home/owner/journal": {
            "closed": 1, "expectancy": 0.5, "win_rate": 1.0}}})
    assert "/home/owner" not in page


def test_desk_web_duplicate_truncated_labels_not_double_counted():
    a, b = "A" * 128 + "1", "A" * 128 + "2"
    page = render_desk_web({
        "closed": 2, "expectancy": 0.5, "win_rate": 0.5,
        "by_playbook": {
            a: {"closed": 1, "expectancy": 0.5, "win_rate": 0.5},
            b: {"closed": 1, "expectancy": 0.5, "win_rate": 0.5}}})
    # The two distinct playbooks must not render as identical rows
    # nor collapse into one payload entry claiming both.
    assert page.count("A" * 64) <= 1
    assert len(_payload(page)["by_playbook"]) <= 1


def test_desk_web_lying_numbers_exact():
    page = render_desk_web({
        "closed": EvilInt(2), "expectancy": EvilFloat(0.5),
        "win_rate": 0.5, "evaluated": 4, "proposed": 2,
        "participation_rate": 0.5})
    assert "Desk expectancy +0.500R over 2 closed" in page


# ---------------------------------------------------------------- reader
def test_reader_model_whitelists_reader_payload():
    m = build_reader_chart_model(
        frames={}, reads={}, entry_clock="H1",
        reader_model={"available": True, "verdict_line": "ok",
                      "token": "SECRETVAL", "blob": "X" * 5000,
                      "rows": [{"tf": "H1", "bias_word": "long",
                                "phase": "p", "state": "agree",
                                "poc": 4200.0, "reaction": "r",
                                "secret": "SECRETVAL"}]})
    blob = json.dumps(m)
    assert "SECRETVAL" not in blob
    assert "X" * 1000 not in blob
    assert m["reader"]["rows"][0]["poc"] == 4200.0


def test_reader_geometry_wrong_side_omitted():
    m = build_reader_chart_model(
        frames={}, reads={}, entry_clock="H1", direction=1,
        entry=100.0, stop=110.0, targets=[90.0, 120.0],
        zone={"top": 100.0, "bottom": 100.0})
    labels = [lv["label"] for lv in m["levels"]]
    assert "stop" not in labels
    assert "target 1" not in labels and "target 2" in labels
    assert "zone top" not in labels


def test_reader_future_bars_and_huge_volume_not_drawn_live():
    future = pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=30)
    idx = pd.DatetimeIndex([future])
    frame = pd.DataFrame(
        {"open": [100.0], "high": [101.0], "low": [99.0],
         "close": [100.0], "volume": [1e300]}, index=idx)
    m = build_reader_chart_model(
        frames={"H1": frame}, reads={}, entry_clock="H1")
    assert m["bars"] == []


def test_reader_page_whitelists_model_and_refuses_hardlink(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    link = tmp_path / "page.html"
    os.link(victim, link)
    out = build_reader_chart_page(
        {"title": "t", "secret_key": "SECRETVAL", "bars": []},
        path=link)
    assert out is None
    assert victim.read_text(encoding="utf-8") == "keep me"
    page_path = tmp_path / "ok.html"
    out = build_reader_chart_page(
        {"title": "t", "secret_key": "SECRETVAL",
         "blob": "Z" * 100000, "bars": []}, path=page_path)
    assert out is not None
    text = page_path.read_text(encoding="utf-8")
    assert "SECRETVAL" not in text and "Z" * 1000 not in text


# ---------------------------------------------------------------- study
def test_chart_page_whitelists_cfg_payload():
    page = build_chart_page({
        "width": 800, "height": 600, "header": {"instrument": "X"},
        "secret_key": "SECRETVAL", "blob": "Z" * 100000, "bars": []})
    assert "SECRETVAL" not in page
    assert "Z" * 1000 not in page


def test_mt5_models_negative_prices_not_charted():
    idx = pd.date_range("2026-01-01", periods=3, freq="h", tz="UTC")
    frame = pd.DataFrame(
        {"open": [100.0] * 3, "high": [101.0] * 3,
         "low": [99.0] * 3, "close": [100.0] * 3}, index=idx)
    models = build_mt5_study_models(
        frame, zone=None, entry=-100.0, stop=-110.0,
        targets=[-90.0], direction=1, broker_stop=-105.0,
        fill_price=-99.0)
    titles = [ln["title"] for c in models for ln in c["lines"]]
    joined = " ".join(titles)
    assert "-100" not in joined and "-110" not in joined
    assert "-90" not in joined and "-105" not in joined
    prices = [ln["price"] for c in models for ln in c["lines"]]
    assert all(p is None or p > 0 for p in prices)


def test_mt5_verdict_lines_bounded_and_geometry_named():
    lines = mt5_verdict_lines(
        direction=1, instrument="X\nFAKE", playbook="p" * 5000,
        shown_score=object(),
        verdict={"amd_phase": "A" * 5000,
                 "qm": {"status": "ok"},
                 "volume": {"volume_ratio": "9" * 5000}},
        bias_d1=99, bias_h4=-99, trigger="T" * 5000,
        clock="C" * 5000, entry=100.0, stop=110.0,
        broker_stop=120.0, fill_price=-5.0, targets=[90.0])
    assert all(len(ln) <= 512 for ln in lines)
    assert all("\n" not in ln for ln in lines)
    assert any("inconsistent" in ln for ln in lines)


def test_render_model_junk_state_no_crash_no_nan_geometry():
    idx = pd.date_range("2026-01-01", periods=5, freq="h", tz="UTC")
    df = pd.DataFrame(
        {"open": [100.0] * 5, "high": [101.0] * 5,
         "low": [99.0] * 5, "close": [100.0] * 5}, index=idx)
    state = NS(
        index=4, close=100.0, range_high=float("nan"), range_low=90.0,
        active_fvgs=[NS(midpoint=float("nan"), direction=1,
                        created_at=0, top=float("inf"), bottom=90.0)],
        active_obs=[NS(direction=1, created_at=0, top=-5.0,
                       bottom=-10.0)],
        pools_above=[NS(price=float("nan"), strength=999)],
        pools_below=[],
        recent_swing_highs=[NS(index="x", price=101.0)],
        recent_swing_lows=[], features=None,
        timestamp=NS(strftime=lambda f: 12345))
    m = build_render_model(df, state)
    for band in m["bands"]:
        assert math.isfinite(band["top"]) and band["top"] > 0
    for ln in m["lines"]:
        assert ln["price"] is None or (
            math.isfinite(ln["price"]) and ln["price"] > 0)
    assert isinstance(m["header"]["timestamp"], str)


def test_safe_json_bounds_strings_and_duplicate_keys_first_wins():
    assert len(dumps_for_html({"x": "A" * 100000})) < 20000
    out = json.loads(dumps_for_html(
        {"a" * 600: 1, "a" * 512 + "b" * 88: 2,
         1: "int", "1": "str"}))
    assert list(out.values()) == [1, "int"] or \
        set(out.values()) == {1, "int"}
    assert json.loads(dumps_for_html({"x": 1e308}))["x"] is None


# ---------------------------------------------------------------- bundle
def _chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def _png(extra=b""):
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + extra
            + _chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + _chunk(b"IEND", b""))


def test_bundle_png_ancillary_text_cannot_smuggle_secret(tmp_path):
    png = _png(_chunk(b"tEXt", b"Comment\x00SECRETVAL /home/owner"))
    with pytest.raises(ValueError):
        build_desk_bundle(out_dir=tmp_path, day=TODAY, png=png,
                          caption="cap")
    # The renderer's own provenance stamp still packs.
    ok = _png(_chunk(b"tEXt", b"Software\x00GoldenSwing charts")
              + _chunk(b"tEXt", b"Renderer\x00matplotlib-fallback"))
    zp, _fam = build_desk_bundle(out_dir=tmp_path, day=TODAY, png=ok,
                                 caption="cap")
    with zipfile.ZipFile(zp) as zf:
        assert b"SECRETVAL" not in zf.read("desk.png")


def test_bundle_stats_without_trades_carry_no_pnl_or_win_rate(tmp_path):
    _zp, fam = build_desk_bundle(
        out_dir=tmp_path, day=TODAY, png=_png(), caption="cap",
        stats={"pnl": 999.0, "win_rate": 100.0, "equity": 5.0})
    assert fam["stats"]["pnl"] is None
    assert fam["stats"]["win_rate"] is None


def test_bundle_caption_path_or_token_refused(tmp_path):
    for cap in ("see /home/owner/journal.jsonl",
                "token=SECRETVAL"):
        with pytest.raises(ValueError):
            build_desk_bundle(out_dir=tmp_path, day=TODAY,
                              png=_png(), caption=cap)


def test_bundle_lying_stats_exact_and_win_loss_consistent(tmp_path):
    _zp, fam = build_desk_bundle(
        out_dir=tmp_path, day=TODAY, png=_png(), caption="cap",
        stats={"trades": 1, "wins": 0, "losses": 1,
               "pnl": EvilFloat(50.0), "win_rate": 100.0})
    # All losses cannot carry +pnl / 100% win rate as fact.
    assert fam["stats"]["pnl"] is None
    assert fam["stats"]["win_rate"] is None


def test_composed_desk_day_contradictions_never_dressed(tmp_path):
    """One forged stats dict through model + ticker + bundle."""
    stats = {"day": "2099-01-01", "pnl": 500.0, "trades": 0,
             "wins": 0, "losses": 0, "win_rate": 100.0,
             "r_net": 50.0, "equity": 10000.0}
    m = build_bento_model(
        stats, kind="desk",
        ticker_text=ticker_line(
            {"symbol": "XAUUSD 9,999 LIVE", "price": 1e14,
             "tick_state": "live", "tick_age_s": 1.0}))
    assert m["day"] == "" and m["pnl_text"] == "—"
    assert "9,999" not in m["ticker_text"]
    # Bundle identity day cannot disagree with stats day.
    with pytest.raises(ValueError):
        build_desk_bundle(
            out_dir=tmp_path, day=TODAY, png=_png(), caption="cap",
            stats=stats)
    _zp, fam = build_desk_bundle(
        out_dir=tmp_path, day=TODAY, png=_png(), caption="cap",
        stats={k: v for k, v in stats.items() if k != "day"})
    assert fam["stats"]["pnl"] is None
    assert fam["stats"]["win_rate"] is None
    # Ancient day is stale identity, already refused; keep pinned.
    old = (date.today() - timedelta(days=400)).isoformat()
    with pytest.raises(ValueError):
        build_desk_bundle(out_dir=tmp_path, day=old, png=_png(),
                          caption="cap")
