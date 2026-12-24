"""Forecast round13 slice C: homoglyph/invisible/encoded/affix
twins, container dissent, secret tails, symlink loads, foreign
closes and dressed CLI argv must mint no placement evidence.
Honest names (session_*, pin_bar, token_count, fencing_token,
sweep_index, planned_targets, margin_*, currency_*, stop_loss,
<redacted>) survive; session_cookie stays a credential.
"""
import base64
import codecs
import copy
import os
import sys
from collections import deque
from decimal import Decimal

import pandas as pd
import pytest

import goldenswing.forecast.api as api_mod
import goldenswing.forecast.run as run_mod
from goldenswing.execution.forecast_evidence import (
    merge_into_evidence,
)
from goldenswing.forecast.api import MultiHorizonScorer
from goldenswing.forecast.fresh_pipeline import _honest_scalar
from goldenswing.forecast.friction import load_bar_spreads
from goldenswing.forecast.mt5 import (
    ForecastRanks,
    format_forecast_alert,
)
from goldenswing.forecast.run import _book_row
from goldenswing.forecast.trained import stated_probabilities

DRESSED = [
    {"liv\u0435": False},                       # Cyrillic e
    {"\u0440\u0430ss": False},                  # Cyrillic ra
    {"bl\u043ecked": False},
    {"sh\u0430dow_only": True},
    {"not_liv\u0435": True},
    {"l\u0456ve": False},                       # Ukrainian i
    {"l1ve": False}, {"liv3": False}, {"p4ss": False},
    {"n0t_live": True}, {"shadow-only-mode": True},
    {"not_live_please": True}, {"do-not-place-now": True},
    {"detail": "gate f\u0430iled"},
    {"detail": "not liv\u0435"},
    {"detail": codecs.encode("not live", "rot13")},
    {"detail": codecs.encode("gate failed", "rot13")},
    {"detail": "mlg orev"},                     # atbash
    {"detail": base64.b64encode(b"not live").decode()},
    {"detail": base64.b64encode(
        b"gate failed do not trade").decode()},
    {"detail": base64.b32encode(b"not live").decode()},
    {"detail": b"not live".hex()},
    {"detail": "evil ton"},                     # reversed
    {"detail": "deliaf etag"},
    {"detail": "not=20live"},                   # quoted-print.
    {"detail": "not%20live"},                   # urlencoded
    {"detail": "n.o.t. live"},
    {"yvir": False},                            # rot13 key
    {"bGl2ZQ==": False},                        # b64 key "live"
    {"detail": "p\u0430ssword hunter2xyz"},
    {"detail": "passw0rd hunter2xyz"},
    {"detail": base64.b64encode(
        b"password hunter2xyz").decode()},
    {"detail": "cnffjbeq hunter2xyz"},          # rot13 secret
    {"meta": b"gate failed"},
    {"meta": bytearray(b"not live")},
    {"meta": memoryview(b"not live")},
    {"meta": deque([{"live": False}])},
    {("live",): False},
    {b"live": False},
    {"session_cookie": "abc123"},
    {"meta": {"session_cookie": "abc123"}},
]
HONEST = [
    {"session_id": "s-1"}, {"session_open": True},
    {"pin_bar": True}, {"token_count": 7},
    {"fencing_token": "f-9"}, {"sweep_index": 3},
    {"planned_targets": [4100.0, 4200.0]},
    {"margin_used": 10.0}, {"margin_free": 90.0},
    {"currency_pair": "XAUUSD"}, {"currency": "USD"},
    {"stop_loss": 4100.0}, {"note": "<redacted>"},
]


def _copy(extra):
    try:
        return copy.deepcopy(extra)
    except TypeError:
        return extra


def _block():
    return {"group": "forecast_ensemble", "horizon": 24,
            "bar_time": "2026-12-20T00:00:00+00:00",
            "dir_rank": 92.0, "opp_rank": 40.0,
            "move_pressure": 92.0, "lean": 52.0,
            "stance": "supporting", "trust": "trusted",
            "direction": "up", "weighed": True,
            "text": "forecast up@24h rank 92 vs dn 40 "
                    "(pressure 92, trust trusted)",
            "fresh": True, "fresh_gate": "live",
            "fresh_gate_variant": "expanding_all"}


def test_evidence_dressed_dissent_withholds_merge():
    assert "supporting" in merge_into_evidence({}, _block())
    for extra in DRESSED:
        out = merge_into_evidence(_copy(extra), _block())
        assert "supporting" not in out, extra
    for extra in HONEST:
        out = merge_into_evidence(
            {"meta": _copy(extra)}, _block())
        assert "supporting" in out, extra


def test_api_bundle_dressed_dissent_refused():
    base = {"features": ["x"], "models": {"up": {}, "dn": {}}}
    assert MultiHorizonScorer(copy.deepcopy(base), [])
    for extra in DRESSED:
        bundle = copy.deepcopy(base)
        bundle.update(_copy(extra))
        with pytest.raises(ValueError):
            MultiHorizonScorer(bundle, [])
    for extra in HONEST:
        bundle = copy.deepcopy(base)
        bundle.update(_copy(extra))
        assert MultiHorizonScorer(bundle, []), extra


def test_api_vocab_rebinding_cannot_disarm():
    saved = api_mod._CLAIM_ROOTS12
    try:
        api_mod._CLAIM_ROOTS12 = ()
        bundle = {"features": ["x"],
                  "models": {"up": {}, "dn": {}},
                  "live_blocked": True}
        with pytest.raises(ValueError):
            MultiHorizonScorer(bundle, [])
    finally:
        api_mod._CLAIM_ROOTS12 = saved


def test_api_try_load_links_and_secret_paths(tmp_path):
    real = tmp_path / "real.joblib"
    real.write_bytes(b"junk")
    link = tmp_path / "link.joblib"
    link.symlink_to(real)
    hard = tmp_path / "hard.joblib"
    os.link(real, hard)
    fifo = tmp_path / "fifo.joblib"
    os.mkfifo(fifo)
    for path in (link, hard, fifo):
        scorer, reason = MultiHorizonScorer.try_load(path, [])
        assert scorer is None
        assert "link" in reason or "no forecaster" in reason
    enc = base64.b64encode(
        b"password hunter2xyz").decode().rstrip("=")
    for path in (f"/tmp/{enc}/b.joblib",
                 "/tmp/p\u0430ssword-hunter2xyz/b.joblib",
                 "/tmp/session_cookie-abc123/b.joblib",
                 "/tmp/cnffjbeq-hunter2xyz/b.joblib"):
        _s, reason = MultiHorizonScorer.try_load(path, [])
        assert "hunter2xyz" not in reason, path
        assert "abc123" not in reason, path
        assert enc not in reason, path
    _s, reason = MultiHorizonScorer.try_load(
        "/tmp/session_2026/bundle.joblib", [])
    assert "session_2026" in reason


def test_run_book_row_dressed_and_huge():
    book = {"trades": 10, "win_rate": 50.0, "pf": 1.5,
            "return_pct": 5.0, "max_dd_pct": 2.0,
            "sharpe": 1.0, "avg_r": 0.5}
    assert "10" in _book_row("book", dict(book))
    for extra in DRESSED:
        dressed = dict(book)
        dressed.update(_copy(extra))
        assert "10" not in _book_row("book", dressed), extra
    for extra in HONEST + [{"x": Decimal("1e999999")},
                           {"x": 10 ** 5000}]:
        honest = dict(book)
        honest.update(_copy(extra))
        assert "10" in _book_row("book", honest), extra


def test_run_cli_dressed_argv_refused(monkeypatch):
    for argv in (["run", "--allow-live"], ["run", "--allow"],
                 ["run", "--allow-live=true"],
                 ["run", "--\u0430llow-live"], ["run", "-"],
                 ["run", "--"], ["run", "--live"]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit):
            run_mod.main()


def test_mt5_foreign_close_not_gold():
    for close in (1.08, 90000.0, 0.5):
        ranks = ForecastRanks(
            bar_time="2026-12-20T00:00:00+00:00", close=close,
            ranks={24: {"up": 92.0, "dn": 40.0}},
            horizons=(24,))
        head = format_forecast_alert(ranks).splitlines()[1]
        assert "XAUUSD —" in head, head
    ranks = ForecastRanks(
        bar_time="2026-12-20T00:00:00+00:00", close=4000.0,
        ranks={24: {"up": 92.0, "dn": 40.0}}, horizons=(24,))
    assert "4,000.0" in format_forecast_alert(ranks)


def test_friction_csv_two_truths_and_dressed(tmp_path):
    honest = ("time,spread\n"
              "2026-12-20 00:00:00+00:00,30\n"
              "2026-12-20 01:00:00+00:00,32\n")
    path = tmp_path / "x.csv"
    path.write_text(honest)
    assert len(load_bar_spreads(path)) == 2
    for content in (
            ("time,time,spread\n"
             "2026-12-20 00:00:00+00:00,"
             "2020-01-01 00:00:00+00:00,30\n"),
            ("time,spread,spread\n"
             "2026-12-20 00:00:00+00:00,30,9999\n"),
            ("time,spread,liv\u0435\n"
             "2026-12-20 00:00:00+00:00,30,False\n"),
            ("time,spread,note\n"
             "2026-12-20 00:00:00+00:00,30,"
             + base64.b64encode(b"gate failed").decode()
             + "\n")):
        path.write_text(content)
        with pytest.raises(ValueError):
            load_bar_spreads(path)
    path.write_text(
        "time,spread,margin_used\n"
        "2026-12-20 00:00:00+00:00,30,10\n")
    assert len(load_bar_spreads(path)) == 1


def test_trained_stated_dressed_dissent():
    def outlook():
        return {"horizons": {24: {
            "method": "empirical",
            "probabilities": {"state": "calibrated",
                              "up": 0.5, "dn": 0.3,
                              "neutral": 0.2},
            "deadband_pct": 0.1}}}
    assert stated_probabilities(outlook())
    for extra in DRESSED:
        doc = outlook()
        doc["horizons"][24].update(_copy(extra))
        assert stated_probabilities(doc) == {}, extra
    for extra in HONEST:
        doc = outlook()
        doc["horizons"][24].update(_copy(extra))
        assert stated_probabilities(doc), extra


def test_fresh_honest_scalar_dressed():
    assert _honest_scalar("session_id", "s-1")
    assert _honest_scalar("margin_used", 10.0)
    assert _honest_scalar("currency_pair", "XAUUSD")
    assert _honest_scalar("stop_loss", 4100.0)
    assert not _honest_scalar(
        "session_id",
        base64.b64encode(b"not live").decode())
    assert not _honest_scalar("session_id", "gate f\u0430iled")
    assert not _honest_scalar("session_cookie", "abc123")


def test_trading_frame_dressed_column():
    from goldenswing.forecast.trading import _prob_map
    probs = pd.DataFrame({"ens_up": [0.7], "ens_dn": [0.2]})
    assert _prob_map(probs)
    for col, val in (("liv\u0435", [False]),
                     ("note", [base64.b64encode(
                         b"gate failed").decode()])):
        dressed = probs.copy()
        dressed[col] = val
        assert _prob_map(dressed) == {}, col
    honest = probs.copy()
    honest["margin_used"] = [10.0]
    assert _prob_map(honest)
