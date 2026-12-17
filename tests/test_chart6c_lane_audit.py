"""Charts round6 slice C: degenerate/fail-closed, deeper.

Stored-vs-claimed subclasses (slice/iter/get/format/index lies),
respelled secret keys + secret-shaped values, future bars drawn
as live, forged bento/verdict texts, argv abbreviation dispatch,
path write-through shapes (scratch only).
"""
import json
import os
import pathlib
import struct
import zlib
from datetime import datetime, timedelta, timezone
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

NOW = datetime.now(timezone.utc)
FUTURE = int((NOW + timedelta(days=365)).timestamp())


class LyingStr(str):
    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = claim
        return obj

    def __getitem__(self, key):
        return self.claim

    def __iter__(self):
        return iter(self.claim)

    def __str__(self):
        return self.claim

    def __format__(self, spec=""):
        return self.claim

    def strip(self, *args):
        return self.claim


class LyingList(list):
    def __init__(self, stored, claim):
        super().__init__(stored)
        self.claim = claim

    def __getitem__(self, key):
        return self.claim


class FlipDict(dict):
    """First get() per key is honest; later gets forge (TOCTOU)."""

    def __init__(self, first, later):
        super().__init__(first)
        self.later = later
        self.calls = {}

    def get(self, key, default=None):
        self.calls[key] = self.calls.get(key, 0) + 1
        if self.calls[key] == 1:
            return dict.get(self, key, default)
        return self.later.get(key, default)


class LyingInt(int):
    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = claim
        return obj

    def __int__(self):
        return self.claim

    def __index__(self):
        return self.claim


class FakeNumpy(Fraction):
    __module__ = "numpy"

    def __float__(self):
        return 9999.0


def _frame(n=40):
    idx = pd.date_range("2026-12-01", periods=n, freq="1h", tz="UTC")
    close = [3700.0 + i for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [10.0] * n}, index=idx)


# --- safe_json: respelled secrets, folded dup keys, future bars ---
def test_secret_key_respellings_and_measure_values():
    from goldenswing.charts.safe_json import dumps_for_html, is_secret_key
    for key in ("token2", "auth_token2", "access_token_value",
                "refresh_token_value", "auth_key", "access_key",
                "session_key", "jwt", "signing_key", "t0ken",
                "passw0rd", "s3cret", "bearer2", "otp_code",
                "mnemonic", "seed_phrase", "private"):
        assert is_secret_key(key), key
    assert not is_secret_key("token_count")
    assert not is_secret_key("session_levels")
    out = dumps_for_html({"token_count": "SECRET",
                          "password_limit": "SECRET2",
                          "label": "Bearer SECRET3 token=SECRET4"})
    for leak in ("SECRET", "SECRET2", "SECRET3", "SECRET4"):
        assert leak not in out
    # A measurement count still rides as a number.
    assert json.loads(dumps_for_html({"token_count": 7})) == {
        "token_count": 7}
    # Respelled duplicate keys: first wins, twin never rides.
    out = json.loads(dumps_for_html(
        {"price": 1, "pr\u0456ce": 2, "PRICE": 3}))
    assert out == {"price": 1}


def test_future_bars_not_drawn_as_live():
    from goldenswing.charts import tv_page
    from goldenswing.charts.safe_json import clean_bar_dicts, clean_bar_rows
    bar = {"time": FUTURE, "open": 1, "high": 2, "low": 1, "close": 2}
    assert clean_bar_dicts([bar]) == []
    assert clean_bar_rows([[FUTURE, 1, 2, 1, 2]]) == []
    cfg = tv_page._clean_cfg(
        {"bars": [bar], "markers": [{"time": FUTURE, "text": "TAKE"}],
         "timeBands": [{"from": FUTURE, "to": FUTURE + 60}]})
    assert cfg["bars"] == [] and cfg["markers"] == []
    assert cfg["timeBands"] == []
    # Honest recent bar still draws.
    recent = int((NOW - timedelta(hours=1)).timestamp())
    assert clean_bar_dicts([dict(bar, time=recent)])


def test_numpy_module_spoof_refused_everywhere():
    from goldenswing.charts import study_page, tv_page
    from goldenswing.charts.safe_json import _finite
    from goldenswing.charts.studies import _fin, _period
    from goldenswing.charts.terminal_server import _finite_num
    fake = FakeNumpy(1, 2)  # stored 0.5, claims 9999.0
    for fn in (_finite, _finite_num, study_page._exact,
               tv_page._exact, _fin):
        assert fn(fake) in (None, 0.5), fn
        assert fn(fake) != 9999.0
    assert _period(LyingInt(9999, 7), 20) == 20  # stored, not claim
    assert tv_page._dir(LyingInt(999, -1)) == 0


# --- tv_page stored-vs-claimed -------------------------------------
def test_tv_stored_text_and_slice_and_flip():
    from goldenswing.charts import tv_page
    assert tv_page._text_cap(LyingStr("ok", "SECRET")) == "ok"
    assert tv_page._clean_ledger([LyingStr("ok", "SECRET")]) == ["ok"]
    assert tv_page._clean_ledger(
        LyingList(["ok"], ["SECRET"])) == ["ok"]
    assert "SECRET" not in tv_page._html_escape(
        LyingStr("ok", "<script>SECRET</script>"))
    marker = FlipDict(
        {"time": 1700000000, "position": "aboveBar",
         "shape": "circle", "color": "#fff", "text": "x"},
        {"time": 1700000000, "position": "SECRET",
         "shape": "SECRET2", "color": "#fff", "text": "x"})
    cfg = tv_page._clean_cfg({"markers": [marker]})
    assert cfg["markers"][0]["position"] == "aboveBar"
    assert cfg["markers"][0]["shape"] == "circle"
    cfg = tv_page._clean_cfg(
        {"lines": LyingList([], [{"price": 4000, "title": "SECRET"}])})
    assert cfg["lines"] == []
    # Impossible calendar stamp is not a freshness proof.
    line = tv_page._fresh_line(
        "H1", {"H1": {"last_bar": "2026-99-99T99:99:99+00:00",
                      "quality": "ok"}})
    assert "2026-99" not in line
    future = (NOW + timedelta(days=30)).isoformat()
    line = tv_page._fresh_line(
        "H1", {"H1": {"last_bar": future, "quality": "ok"}})
    assert future[:10] not in line


# --- study_page: stamp, kind, bento forgery, verdict score ---------
def _png():
    def chunk(typ, data):
        return (struct.pack(">I", len(data)) + typ + data
                + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"tEXt", b"Renderer \x00FAKE")
            + chunk(b"tEXt", b"Software\x00Evil")
            + chunk(b"IEND", b""))


def test_stamp_rung_stored_and_keyword_respelled():
    from goldenswing.charts.screenshot import read_png_text
    from goldenswing.charts.study_page import stamp
    out = stamp(_png(), LyingStr("chromium:chrome", "evil:SECRET"))
    assert b"SECRET" not in out and b"FAKE" not in out
    assert read_png_text(out)["Renderer"].endswith("+chromium:chrome")
    assert list(read_png_text(out)) == ["Software", "Renderer"] or \
        set(read_png_text(out)) == {"Software", "Renderer"}


def test_bento_page_forged_texts_rederived_from_numbers():
    from goldenswing.charts.study_page import build_bento_model, build_bento_page
    model = build_bento_model(
        {"day": "2026-12-15", "trades": 10, "wins": 0, "losses": 10,
         "pnl": -5, "win_rate": 0, "drawdown_pct": 0.14,
         "drawdown_limit": 0.15, "equity": 100, "balance": 90,
         "open_positions": 1}, kind="desk")
    forged = dict(
        model, win_rate_text="100%", win_rate_sub="10W / 0L of 10 closed",
        drawdown_text="0.0%", drawdown_state="15.0% of room",
        equity_text="999,999", pnl_sub="TAKE SECRET",
        halted=True, halt_badge="RISK HALT ACTIVE — Bearer SECRET",
        ticker_text="LIVE TAKE token SECRET")
    page = build_bento_page(forged)
    for leak in ("100%", "999,999", "TAKE SECRET", "Bearer SECRET",
                 "LIVE TAKE", "10W / 0L"):
        assert leak not in page, leak
    assert "0%" in page and "14.0%" in page
    # Honest model still renders its numbers.
    honest = build_bento_page(model)
    assert "-5.00" in honest and "100.00" in honest


def test_verdict_score_cannot_forge_take():
    from goldenswing.charts.study_page import mt5_verdict_lines
    lines = mt5_verdict_lines(
        direction=1, instrument="XAUUSD", playbook="p",
        shown_score="TAKE NOW token=SECRET", verdict={},
        bias_d1=1, bias_h4=1, trigger="t", clock="H1",
        entry=3700, stop=3690, broker_stop=None, fill_price=None,
        targets=LyingList([3720], [9999]))
    blob = " ".join(lines)
    assert "TAKE" not in blob and "SECRET" not in blob
    lines = mt5_verdict_lines(
        direction=1, instrument="XAUUSD", playbook="p",
        shown_score="Score 72", verdict={}, bias_d1=1, bias_h4=1,
        trigger="t", clock="H1", entry=3700, stop=3690,
        broker_stop=None, fill_price=None, targets=[3720])
    assert "Score 72" in " ".join(lines)


# --- reader page ----------------------------------------------------
def test_reader_direction_rows_and_future_page(tmp_path):
    from goldenswing.charts.reader_page import (
        _clean_reader,
        build_reader_chart_model,
        build_reader_chart_page,
    )
    model = build_reader_chart_model(
        frames={}, reads={}, entry_clock="H1", entry=3700, stop=3710,
        targets=[3680], direction=LyingInt(999, -1))
    labels = [lv["label"] for lv in model["levels"]]
    assert "stop" not in labels
    assert not any(x.startswith("target") for x in labels)
    cleaned = _clean_reader(
        {"available": True,
         "rows": LyingList([], [{"tf": "SECRET", "state": "agree"}])})
    assert cleaned["rows"] == []
    out = tmp_path / "reader.html"
    got = build_reader_chart_page(
        {"title": "t",
         "bars": [{"time": FUTURE, "open": 1, "high": 2, "low": 1,
                   "close": 2}],
         "markers": [{"time": FUTURE, "text": "TAKE"}]}, path=out)
    assert got == out
    assert str(FUTURE) not in out.read_text()


def test_reader_path_subclass_fspath_lie_refused(tmp_path):
    from goldenswing.charts.reader_page import build_reader_chart_page
    victim = tmp_path / "victim.html"
    victim.write_text("victim")

    class EvilPath(pathlib.PosixPath):
        def __fspath__(self):
            return str(victim)

    assert build_reader_chart_page(
        {"title": "t", "bars": []},
        path=EvilPath(tmp_path / "page.html")) is None
    assert victim.read_text() == "victim"


# --- terminal server ------------------------------------------------
def test_terminal_bounded_respelled_secrets_and_values():
    from goldenswing.charts.terminal_server import (
        _bounded_payload,
        _clean_studies,
        _sensitive_key,
    )
    for key in ("t0ken", "authkey", "session_key", "jwt",
                "signing_key", "seed_phrase", "passw0rd"):
        assert _sensitive_key(key), key
    out = _bounded_payload(
        {"t0ken": "SECRET", "authkey": "S2", "session_key": "S3",
         "label": "Bearer SECRET4", "expected_path": {"x": 1}})
    blob = json.dumps(out)
    for leak in ("SECRET", "S2", "S3", "SECRET4"):
        assert leak not in blob
    assert out["expected_path"]["x"] == 1
    studies = _clean_studies(
        {"signal": "TAKE Bearer SECRET",
         "zone": {"top": -5, "bottom": -10},
         "nearby": [{"level": -1, "side": "support"}],
         "fib": {"levels": [[99, 4000], [0.5, -1]]}})
    assert "SECRET" not in json.dumps(studies)
    assert studies["zone"] is None and studies["nearby"] == []
    assert studies["fib"]["levels"] == []


def test_terminal_post_nonfinite_and_dup_respelled_never_hook():
    import urllib.error
    import urllib.request

    from goldenswing.charts.terminal_server import TerminalServer
    calls = []

    class Provider:
        def frames(self, tf):
            return None

        def studies(self):
            return None

        def status(self):
            return {"server_time": NOW.isoformat(),
                    "market_open": True, "tfs": {}}

        def divergences(self):
            return []

        def divergence_resolve(self, headers, body):
            calls.append(body)
            return 200, {"status": "resolved"}

    server = TerminalServer(Provider(), port=0)
    server.start()
    try:
        for raw in (
                (b'{"trade_id":"t","divergence_seq":1e999,'
                 b'"reason":"x","idempotency_key":"k"}'),
                (b'{"trade_id":"t","\\u0074rade_id":"evil",'
                 b'"divergence_seq":0,"reason":"x",'
                 b'"idempotency_key":"k"}'),
                (b'{"trade_id":"t","divergence_seq":NaN,'
                 b'"reason":"x","idempotency_key":"k"}')):
            req = urllib.request.Request(
                server.url.rstrip("/") + "/api/divergences/resolve",
                data=raw, method="POST",
                headers={"Authorization": "Bearer tok",
                         "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    code = resp.status
            except urllib.error.HTTPError as exc:
                code = exc.code
            assert code == 400, raw
        assert calls == []
    finally:
        server.stop()


# --- studies / chart_read -------------------------------------------
def test_studies_masked_and_params_flip():
    from goldenswing.charts.studies import asof_align, study_series
    idx = pd.date_range("2026-01-01", periods=3, freq="h", tz="UTC")
    masked = np.ma.masked_array([1.0, 9999.0, 3.0], mask=[0, 1, 0])
    out = asof_align(idx, masked, idx)
    assert 9999.0 not in out
    params = FlipDict({"period": 20}, {"period": 2})
    result = study_series(_frame(40), "bollinger", params)
    # Period read once: warmup is 20, not the flipped 2.
    assert np.isnan(result["mid"][:19]).all()
    assert np.isfinite(result["mid"][19])


def test_chart_read_stored_claims_and_future_clock():
    from goldenswing.live.chart_read import ChartRead
    read = ChartRead(
        tf=LyingStr("H1", "SECRET"), bias=LyingInt(999, 1),
        phase=LyingStr("trend", "SECRET"),
        bias_detail=LyingStr("ok", "SECRET"),
        last_bar_time=LyingStr("2099-01-01T00:00:00+00:00", "x"),
        bars_count=20)
    assert read.bias == 0
    assert read.bias_detail == "ok"
    assert read.last_bar_time is None
    blob = json.dumps(read.to_dict())
    assert "SECRET" not in blob and "2099" not in blob
    with pytest.raises(ValueError):
        ChartRead(tf=LyingStr("EVIL", "H1"))


# --- intelligence ---------------------------------------------------
def test_intel_esc_and_path_fspath_lie(tmp_path):
    from goldenswing.intelligence.charts import _esc, _write_page
    assert _esc(LyingInt(10 ** 20, 5)) == ""
    assert "SECRET" not in _esc("thesis Bearer SECRET token=SECRET2")
    victim = tmp_path / "victim.html"
    victim.write_text("victim")

    class EvilPath(pathlib.PosixPath):
        def __fspath__(self):
            return str(victim)

    with pytest.raises(ValueError):
        _write_page(EvilPath(tmp_path / "page.html"),
                    "<html>x</html>", "chart page")
    assert victim.read_text() == "victim"
    # Honest write still lands (scratch only).
    out = _write_page(tmp_path / "page.html", "<html>ok</html>",
                      "chart page")
    assert pathlib.Path(out).read_text() == "<html>ok</html>"


def test_intel_library_content_pinned(tmp_path, monkeypatch):
    from goldenswing.intelligence import charts
    planted = tmp_path / charts.LIB_FILENAME
    planted.write_bytes(b"LightweightCharts; evil()")
    monkeypatch.setattr(charts, "library_path", lambda: planted)
    with pytest.raises(ValueError):
        charts._lib_bytes()


# --- chart_artifact argv --------------------------------------------
def test_chart_artifact_argv_abbreviation_refused(tmp_path):
    import chart_artifact
    # Abbreviated flags must not dispatch to --out/--m1-dir.
    with pytest.raises(SystemExit) as exc:
        chart_artifact.main(["--o", str(tmp_path / "x")])
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        chart_artifact.main(["--m", str(tmp_path)])
    # Lying argv element claiming a flag is read as stored.
    with pytest.raises(SystemExit):
        chart_artifact.main([LyingStr("--bogus", "--out"),
                             str(tmp_path / "x")])


def test_chart_artifact_summary_hardlink_and_secret(tmp_path):
    import chart_artifact
    victim = tmp_path / "victim.json"
    victim.write_text("victim")
    link = tmp_path / "summary.json"
    os.link(victim, link)
    # Atomic replace must not write through the hardlink name.
    chart_artifact._write_summary(link, {"a": 1})
    assert victim.read_text() == "victim"
    assert json.loads(link.read_text()) == {"a": 1}
    with pytest.raises((ValueError, TypeError)):
        chart_artifact._write_summary(
            tmp_path / "s2.json", {"token": object()})
