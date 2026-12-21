"""Forecast round11 slice C: plural/compound/reversed/encoded
vocabulary, placement-blind payload twins, callback TOCTOU
snapshots, lying argv containers, secret dress in CLI paths,
forged PASS manifests, and future-block minting must mint no
live forecast, evidence vote, or alert.  Honest controls pass.
"""
import base64
import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "scripts"))

import forecast as fc_script
import forecast_fresh_gate as ffg
import forecast_fresh_pipeline as ffp
import train_forecast as tf_script
import validate_forecast as vf_script

from goldenswing.execution.forecast_evidence import (
    forecast_block,
    merge_into_evidence,
    trust_state,
)
from goldenswing.forecast.fresh_pipeline import (
    evaluate_fresh,
    fresh_gate_live,
    select_live,
)
from goldenswing.forecast.mt5 import (
    ForecastRanks,
    MT5Forecaster,
    format_forecast_alert,
    notable,
)

_PARTS = ["pass", "word", " is ", "hunter", "2xyz"]
SECRET = "".join(_PARTS)
EXTRAS = ["passes", "verdicts", "promotions", "approvals",
          "gate_passes", "live_votes", "is_live_now",
          "allowed_live", "shadow_disabled", "no_shadow",
          "unblocked", "enabled", "tradable", "bullish",
          "buy", "longs", "up_ranks", "weigheds"]


def _honest_payload(blocks=1):
    n = blocks * 168
    measured = {
        "out_of_sample": {"n_holdout": n, "auc_up": 0.70,
                          "auc_dn": 0.68, "horizon": 24},
        "calibration": {"n": n, "ece": 0.03},
        "friction": {"n_signals": 40, "n_refused": 0,
                     "refused_ratio": 0.0, "hit_rate": 0.65},
        "stability": {"chunks": [{"n": n // 3, "auc": 0.68}] * 3,
                      "pooled_auc": 0.68}}
    gates = {name: {"verdict": "PASS", "detail": "ok",
                    "measured": copy.deepcopy(measured[name])}
             for name in measured}
    live = {"n_scored": n, "abstained": 0, "fit_failures": 0,
            "auc_up": 0.70, "auc_dn": 0.68, "ece_up": 0.03,
            "fired": 40, "hit_rate": 0.65,
            "verdict": {"live_allowed": True, "status": "live",
                        "blockers": [], "gates": gates}}
    blocked = {"n_scored": n, "abstained": 0,
               "fit_failures": 0, "auc_up": 0.50,
               "auc_dn": 0.50, "ece_up": 0.20, "fired": 0,
               "hit_rate": None,
               "verdict": {"live_allowed": False,
                           "status": "blocked",
                           "blockers": ["out_of_sample"],
                           "gates": {}}}
    return {"live_allowed": True, "status": "live",
            "live_variant": "expanding_all",
            "blocks_evaluated": blocks,
            "fresh_rows_graded": n,
            "variants": {
                "expanding_all": live,
                "trend_matched": copy.deepcopy(blocked),
                "vol_matched": copy.deepcopy(blocked),
                "trend_vol_matched": copy.deepcopy(blocked)}}


def _book():
    return {"horizons": {"24": {
        "up": {"n": 100, "base_rate": 0.30,
               "bands": [{"band": "80-90", "n": 15,
                          "rate": 0.40},
                         {"band": "90+", "n": 10,
                          "rate": 0.50}]},
        "dn": {"n": 100, "base_rate": 0.30, "bands": []},
        "magnitude": {"n": 100, "base_rate": 0.30,
                      "bands": []}}}}


class _Ranks:
    bar_time = "2026-12-20T00:00:00+00:00"

    def rank(self, horizon, word):
        return 92.0 if word == "up" else 40.0


# ── synonym / plural / compound / encoded vocabulary ────────

def test_plural_compound_synonym_extras_no_live_no_alert():
    honest = {"expanding_all": {"verdict": {
        "live_allowed": True, "status": "live",
        "blockers": []}}}
    assert select_live(copy.deepcopy(honest)) == "expanding_all"
    for extra in EXTRAS:
        forged = copy.deepcopy(honest)
        forged["expanding_all"][extra] = False
        assert select_live(forged) is None, extra
        forged = copy.deepcopy(honest)
        forged["expanding_all"]["verdict"][extra] = False
        assert select_live(forged) is None, extra
    ranks = ForecastRanks("2026-12-20", 4000.0,
                          {24: {"up": 95, "dn": 5}}, (24,))
    assert notable(ranks) == ("up", 24, 95.0)
    for extra in EXTRAS + ["close", SECRET]:
        forged = ForecastRanks(
            "2026-12-20", 4000.0,
            {24: {"up": 95, "dn": 5, extra: 0}}, (24,))
        assert notable(forged) is None, extra
        forged = ForecastRanks(
            "2026-12-20", 4000.0,
            {24: {"up": 95, "dn": 5}, extra: 0}, (24,))
        assert notable(forged) is None, extra


def test_double_and_reversed_encoded_extras_no_alert():
    encoded = [
        base64.b64encode(base64.b64encode(b"live")).decode(),
        base64.b64encode(b"evil").decode(),  # reversed live
        base64.b64encode(b"live").decode()[::-1],
        "&#108;&#105;&#118;&#101;",  # HTML entities: live
        "&#117;&#112;",  # up
    ]
    for extra in encoded:
        forged = ForecastRanks(
            "2026-12-20", 4000.0,
            {24: {"up": 95, "dn": 5, extra: 0}}, (24,))
        assert notable(forged) is None, extra
        variants = {"expanding_all": {
            "verdict": {"live_allowed": True, "status": "live",
                        "blockers": []}, extra: False}}
        assert select_live(variants) is None, extra


def test_trust_book_twins_and_extras_unproven():
    assert trust_state(_book(), 24, "up")["state"] == "trusted"

    def mutated(fn):
        book = _book()
        fn(book)
        return trust_state(book, 24, "up")["state"]

    assert mutated(lambda b: b.update(live=True)) == "unproven"
    assert mutated(lambda b: b["horizons"].update(
        {24: {"up": {"n": 1}}})) == "unproven"
    assert mutated(lambda b: b["horizons"].update(
        {"024": {"up": {"n": 1}}})) == "unproven"
    assert mutated(lambda b: b["horizons"]["24"].update(
        long={"n": 1})) == "unproven"
    assert mutated(lambda b: b["horizons"]["24"]["up"].update(
        trusted=False)) == "unproven"
    assert mutated(lambda b: b["horizons"]["24"]["up"][
        "bands"][0].update(passes=False)) == "unproven"
    assert mutated(lambda b: b["horizons"]["24"].update(
        passes=True)) == "unproven"


# ── forged gate PASS: placement twins, future blocks ────────

def test_payload_placement_twins_blocked():
    assert fresh_gate_live(_honest_payload()) is True

    def mutated(fn):
        payload = _honest_payload()
        fn(payload)
        return fresh_gate_live(payload)

    assert mutated(lambda p: p.update(auc_up=0.1)) is False
    assert mutated(lambda p: p["variants"][
        "expanding_all"].update(
            live_allowed=False, status="blocked")) is False
    assert mutated(lambda p: p["variants"][
        "expanding_all"].update(refused=999)) is False
    assert mutated(lambda p: p["variants"]["expanding_all"][
        "verdict"]["gates"]["stability"]["measured"].update(
            pooled_auc_up=0.1, pooled_auc_dn=0.1)) is False
    assert mutated(lambda p: p["variants"]["expanding_all"][
        "verdict"]["gates"]["out_of_sample"][
            "measured"].update(hit_rate=0.0, ece=0.99)) is False
    assert mutated(lambda p: p["variants"]["expanding_all"][
        "verdict"]["gates"]["out_of_sample"][
            "measured"].update(auc=0.1)) is False
    assert mutated(lambda p: p["variants"]["expanding_all"][
        "verdict"]["gates"]["out_of_sample"].update(
            detail="AUC up 0.100 / down 0.100 below 0.55")
    ) is False
    assert mutated(lambda p: p["variants"]["expanding_all"][
        "verdict"]["gates"]["stability"]["measured"][
            "chunks"][0].update(hit_rate=0.0)) is False
    assert mutated(lambda p: p["variants"]["expanding_all"][
        "verdict"]["gates"]["calibration"].update(
            live_allowed=False)) is False


def test_future_blocks_cannot_mint_fresh_pass():
    # 50 weekly blocks cannot exist days after FRESH_START,
    # however internally consistent the forged payload is.
    assert fresh_gate_live(_honest_payload(blocks=5000)) is False
    assert fresh_gate_live(_honest_payload(blocks=1)) is True


def test_json_manifest_contradictions_downgraded():
    for mod in (ffp, ffg):
        out = mod._json_safe({
            "live_allowed": True, "status": "blocked",
            "verdict": {"live_allowed": True,
                        "status": "blocked",
                        "blockers": ["friction"]}})
        assert out["live_allowed"] is False
        assert out["verdict"]["live_allowed"] is False
        forged = _honest_payload()
        forged["variants"]["expanding_all"]["auc_up"] = 0.1
        out = mod._json_safe(forged)
        assert out["live_allowed"] is False
        honest = mod._json_safe(_honest_payload())
        if mod is ffp:
            assert honest["live_allowed"] is True


# ── callback TOCTOU snapshots ───────────────────────────────

def test_evidence_bar_time_snapshot_before_rank():
    class Flip(_Ranks):
        bar_time = "2000-01-01T00:00:00+00:00"

        def rank(self, horizon, word):
            self.bar_time = "2026-12-20T00:00:00+00:00"
            return 92.0 if word == "up" else 40.0

    block = forecast_block(
        ranks=Flip(), direction=1, horizon=24, fresh=True,
        book_view=_book(), fresh_gate=_honest_payload())
    assert block["bar_time"] == "2000-01-01T00:00:00+00:00"
    honest = forecast_block(
        ranks=_Ranks(), direction=1, horizon=24, fresh=True,
        book_view=_book(), fresh_gate=_honest_payload())
    assert honest["weighed"] is True


def test_merge_deepcopy_callback_cannot_forge_block():
    block = {"group": "forecast_ensemble", "weighed": False}

    class Evil:
        def __deepcopy__(self, memo):
            block.update(
                weighed=True, trust="trusted", fresh=True,
                fresh_gate="live",
                fresh_gate_variant="expanding_all",
                stance="supporting", horizon=24,
                direction="up", dir_rank=92.0, opp_rank=40.0,
                move_pressure=92.0, lean=52.0,
                bar_time="2026-12-20T00:00:00+00:00",
                text="forecast up@24h rank 92 vs dn 40 "
                     "(pressure 92, trust trusted)")
            return {}

    merged = merge_into_evidence({"x": Evil()}, block)
    assert "supporting" not in merged
    honest = forecast_block(
        ranks=_Ranks(), direction=1, horizon=24, fresh=True,
        book_view=_book(), fresh_gate=_honest_payload())
    assert merge_into_evidence({}, honest)["supporting"]
    for extra in EXTRAS:
        forged = copy.deepcopy(honest)
        forged[extra] = False
        assert merge_into_evidence({}, forged) == {}, extra


def test_mt5_format_and_decide_snapshots():
    class Flip(ForecastRanks):
        def rank(self, horizon, direction):
            self.close = 9999.0
            self.bar_time = "2026-12-20"
            self.horizons = [24, 72]
            return 95.0 if direction == "up" else 5.0

    text = format_forecast_alert(Flip(
        "2026-12-19", 4000.0, {24: {"up": 95, "dn": 5}}, (24,)))
    assert "4,000.0 @ 2026-12-19" in text
    assert "3d" not in text

    forecaster = MT5Forecaster(bundle_path="unused")

    class FlipAbove(ForecastRanks):
        def rank(self, horizon, direction):
            forecaster._above[("up", 24)] = True
            return 95.0 if (horizon == 24
                            and direction == "up") else 5.0

    alert, _note = forecaster._decide(FlipAbove(
        "2026-12-20", 4000.0, {24: {"up": 95, "dn": 5}}, (24,)))
    assert alert is not None


def test_evidence_text_truncates_rank_hair():
    class Hair(_Ranks):
        def rank(self, horizon, word):
            return 99.6 if word == "up" else 40.4

    block = forecast_block(
        ranks=Hair(), direction=1, horizon=24, fresh=True,
        book_view=_book(), fresh_gate=_honest_payload())
    assert block["weighed"] is True
    assert "rank 99 " in block["text"]
    assert "(pressure 99," in block["text"]
    assert merge_into_evidence({}, block)["supporting"]


# ── evaluate_fresh vocabulary / regimes twins ───────────────

def _fresh_frame(columns):
    idx = pd.date_range("2026-11-01", periods=1300, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {c: np.linspace(0.0, 1.0, len(idx)) for c in columns},
        index=idx), idx


def _perfect(yu, yd):
    def fit_predict(_x, _a, _b, _train, rows):
        return (np.where(yu[rows] > 0, 0.9, 0.1),
                np.where(yd[rows] > 0, 0.9, 0.1),
                np.where(yu[rows] > 0, 0.9, 0.1))
    return fit_predict


def test_evaluate_fresh_synonym_column_and_regime_twin():
    yu = np.tile([1.0, 0.0], 650)
    yd = 1.0 - yu
    frame, _idx = _fresh_frame(["feature_a"])
    honest = evaluate_fresh(
        frame, yu, yd, np.full(1300, 10.0),
        np.full(1300, 0.01), fit_predict=_perfect(yu, yd))
    assert honest["live_allowed"] is True
    for col in ("live_allowed", "passes", "gate_passes"):
        forged, _ = _fresh_frame([col, "feature_a"])
        with pytest.raises(ValueError):
            evaluate_fresh(
                forged, yu, yd, np.full(1300, 10.0),
                np.full(1300, 0.01),
                fit_predict=_perfect(yu, yd))
    regimes = pd.DataFrame({
        "trend": np.ones(1300, dtype=int),
        "vol": np.zeros(1300, dtype=int),
        " trend": -np.ones(1300, dtype=int)}, index=frame.index)
    out = evaluate_fresh(
        frame, yu, yd, np.full(1300, 10.0),
        np.full(1300, 0.01), regimes=regimes,
        fit_predict=_perfect(yu, yd))
    # Twin regime column: matched variants state nothing.
    assert out["variants"]["trend_matched"]["n_scored"] == 0


# ── CLI: lying argv, abbreviation, secret paths ─────────────

class _Lying(list):
    def __init__(self, first, later):
        self._first, self._later, self._n = first, later, 0

    def __iter__(self):
        self._n += 1
        return iter(self._first if self._n == 1 else self._later)


def test_cli_lying_argv_snapshot_and_type_dress(tmp_path,
                                                monkeypatch,
                                                capsys):
    # Duplicate flag appearing only on the second iteration
    # must not reach argparse last-wins.
    code = vf_script.main(_Lying(
        ["--journal", str(tmp_path / "a.jsonl")],
        ["--journal", str(tmp_path / "a.jsonl"),
         "--journal", str(tmp_path / "b.jsonl")]))
    assert code == 2
    assert "b.jsonl" not in capsys.readouterr().err
    assert vf_script.main([b"--journal", b"x"]) == 2
    assert vf_script.main("--journal x") == 2
    # Destination flipped on the second iteration is ignored:
    # the snapshotted first argv is the stated one.
    monkeypatch.setattr(fc_script, "run", lambda: object())
    monkeypatch.setattr(fc_script, "build_report",
                        lambda _r: "report")
    first = tmp_path / "first.md"
    second = tmp_path / "second.md"
    code = fc_script.main(_Lying(
        ["--out", str(first)], ["--out", str(second)]))
    assert code == 2
    assert not first.exists() and not second.exists()
    assert fc_script.main(["--out", str(first)]) == 0
    assert first.exists()
    # Abbreviated flags stay refused, without echo.
    with pytest.raises(SystemExit) as exc:
        fc_script.main(["--ou", str(first)])
    assert exc.value.code == 2


def test_cli_secret_paths_never_echoed(tmp_path, monkeypatch,
                                       capsys):
    monkeypatch.setattr(fc_script, "run", lambda: object())
    monkeypatch.setattr(fc_script, "build_report",
                        lambda _r: "report")
    out = tmp_path / f"{SECRET}.md"
    assert fc_script.main(["--out", str(out)]) == 0
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    code = vf_script.main(
        ["--journal", str(tmp_path / f"{SECRET}.jsonl")])
    assert code == 2
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    code = ffp.main(["--export", str(tmp_path / SECRET)])
    assert code == 2
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err


def test_train_bundle_secret_metadata_refused(tmp_path):
    bundle = {"models": {}, "features": ["feature_a"],
              "base_rates": {"up": 0.5, "dn": 0.5},
              "trained_through": SECRET,
              "definition": SECRET, "horizons": {}}
    with pytest.raises(ValueError):
        tf_script._save_bundle(bundle, tmp_path / "b.joblib")
    assert not (tmp_path / "b.joblib").exists()
    bundle["trained_through"] = "2026-12-20 00:00:00+00:00"
    bundle["definition"] = (
        "big move = favourable excursion >= 1x ATR before "
        "adverse >= 1x ATR within 72 H1 bars")
    bundle["features"] = [SECRET]
    with pytest.raises(ValueError):
        tf_script._save_bundle(bundle, tmp_path / "b.joblib")


def test_composed_forgeries_still_blocked_honest_live():
    # Every forgery layer at once: plural extras, placement
    # twins, future blocks, trust twins — no vote; the honest
    # composition beside it still weighs.
    payload = _honest_payload(blocks=5000)
    payload["passes"] = True
    book = _book()
    book["horizons"]["24"]["up"]["trusted"] = True
    block = forecast_block(
        ranks=_Ranks(), direction=1, horizon=24, fresh=True,
        book_view=book, fresh_gate=payload)
    assert block["weighed"] is False
    assert merge_into_evidence({}, block) == {}
    honest = forecast_block(
        ranks=_Ranks(), direction=1, horizon=24, fresh=True,
        book_view=_book(), fresh_gate=_honest_payload())
    assert honest["weighed"] is True
    assert merge_into_evidence({}, honest)["supporting"]
