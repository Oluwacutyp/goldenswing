"""End-to-end forecaster run: data -> states -> features -> labels ->
purged walk-forward -> evaluation -> trading tests -> FORECAST.md.

The trading anchor is VALIDATION.md's Combo-A book (+25.62%, PF 1.22,
199 trades @ >=60): the gate test's full-window plain book must
reproduce it, or the comparison means nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..backtest.data import REPO_ROOT, load_gold_h1, load_peers
from ..features import FeatureEngine
from ..golden.detector import GoldenSwingDetector
from ..reader.reader import MarketReader
from . import evaluate, trading
from .features import build_feature_frame, combo_a_config, detector_opinions
from .labels import HORIZON, build_labels
from .walkforward import run_walk_forward

# Round12 plain-English / nested-wrapper dissent + plain-
# phrase secrets.  Honest names (session_*, pin_bar,
# token_count, fencing_token, sweep_index, planned_targets,
# <redacted>) survive; a second live/pass/blocked statement
# in an extra meta/execution/detail wrapper does not.
_CLAIM_ROOTS12 = (
    "live", "pass", "verdict", "shadow", "blocked", "failed",
    "failure", "refused", "refusal", "rejected", "veto",
    "abstain", "untrusted", "trusted", "weighed", "graduat",
    "approved", "cleared", "promot", "placement", "tradable",
    "tradeable", "donottrade", "donotplace", "donotweigh",
    "anticalibrated", "unblocked", "enabled")
_HONEST12 = frozenset({
    "sessionid", "sessionopen", "sessionclose",
    "sessionstart", "sessionend", "sessiondate",
    "sessionindex", "sessioncount", "pinbar", "tokencount",
    "fencingtoken", "sweepindex", "plannedtargets",
    "redacted"})
_SECRET12 = (
    "recoveryphrase", "seedphrase", "mnemonicphrase",
    "passcode", "passphrase", "password", "privatekey",
    "apikey", "secretkey", "iban", "cvv", "cardnumber",
    "bearertoken")


def _norm12(text) -> str:
    if type(text) is not str:
        return ""
    import unicodedata as _ud
    norm = _ud.normalize("NFKC", text).casefold()
    return "".join(ch for ch in norm if ch.isalnum())


def _secret12(text) -> bool:
    compact = _norm12(text)
    return bool(compact) and compact != "redacted" and any(
        root in compact for root in _SECRET12)


def _phrase_dissent12(text) -> bool:
    if type(text) is not str:
        return False
    if _secret12(text):
        return True
    import re as _re
    import unicodedata as _ud
    words = _re.findall(
        r"[a-z0-9]+",
        _ud.normalize("NFKC", text).casefold())
    joined = " ".join(words)
    if joined in ("pass", "passed", "live", "trusted",
                  "approved", "cleared", "graduated",
                  "weighed", "blocked", "failed", "fail"):
        return True
    if any(p in joined for p in (
            "gate failed", "gate passed", "do not trade",
            "do not place", "do not weigh", "do not use",
            "not live", "live blocked", "live allowed",
            "shadow only", "placement refused",
            "placement denied", "anti calibrated",
            "not trusted", "no vote", "vote withheld")):
        return True
    return any(w in words for w in (
        "failed", "failure", "blocked", "refused",
        "rejected", "veto", "abstain", "untrusted"))


def _claim_key12(key) -> bool:
    norm = _norm12(key)
    if not norm or norm in _HONEST12:
        return False
    if norm.startswith("session") and norm[7:] in (
            "id", "open", "close", "start", "end", "date",
            "index", "count"):
        return False
    return any(root in norm for root in _CLAIM_ROOTS12)


def _dissent12(node, _depth=0, _seen=None) -> bool:
    if _depth > 6:
        return True
    if type(node) is str:
        return _phrase_dissent12(node)
    if node is None or type(node) in (bool, int, float):
        return False
    if hasattr(node, "__next__") and hasattr(node, "__iter__"):
        return True
    if type(node) is dict:
        _seen = _seen if _seen is not None else set()
        if id(node) in _seen:
            return True
        _seen = _seen | {id(node)}
        for key, value in node.items():
            if type(key) is str and _norm12(key) in (
                    "meta", "detail", "execution", "note"):
                # A nested wrapper carrying a False leaf is
                # dissent even when its inner keys are plain
                # ("execution": {"place": False}).
                def _false_leaf(v, _d=0):
                    if v is False:
                        return True
                    if _d > 6:
                        return True
                    if type(v) is dict:
                        return any(_false_leaf(x, _d + 1)
                                   for x in v.values())
                    if type(v) in (list, tuple, set,
                                   frozenset):
                        return any(_false_leaf(x, _d + 1)
                                   for x in v)
                    return False
                if _false_leaf(value):
                    return True
            if type(key) is str and (
                    _secret12(key) or _claim_key12(key)
                    or _phrase_dissent12(key)):
                return True
            if _dissent12(value, _depth + 1, _seen):
                return True
        return False
    if type(node) in (list, tuple, set, frozenset):
        return any(_dissent12(v, _depth + 1, _seen)
                   for v in node)
    return False



@dataclass
class ForecastRun:
    bars: int
    start: str
    end: str
    oof_bars: int
    oof_start_bar: int
    base_rate_up: float
    base_rate_dn: float
    auc: pd.DataFrame
    quality_up: pd.DataFrame
    quality_dn: pd.DataFrame
    calib_up: pd.DataFrame
    calib_dn: pd.DataFrame
    gate: dict
    standalone: dict
    control: dict = field(default_factory=dict)
    importance: list = field(default_factory=list)


def run(df: pd.DataFrame | None = None,
        peers: dict | None = None) -> ForecastRun:
    if df is None:
        df = load_gold_h1()
    if peers is None:
        peers = load_peers()

    states = MarketReader().read(df)
    FeatureEngine().attach(df, states, peers)
    from ._guard import _numeric_array
    atr = _numeric_array([s.atr for s in states])

    opinions = detector_opinions(states)
    X = build_feature_frame(states, opinions)
    labels = build_labels(df, atr, horizon=HORIZON)
    labels.index = pd.RangeIndex(len(df))

    wf = run_walk_forward(X, labels, horizon=HORIZON)
    probs = wf.probs

    det_signed = (opinions["det_score"] * opinions["det_dir"])
    det_signed.index = pd.RangeIndex(len(df))
    auc = evaluate.auc_table(probs, labels, det_signed)
    quality_up = evaluate.alert_quality(probs, labels, "ens_up", "y_up")
    quality_dn = evaluate.alert_quality(probs, labels, "ens_dn", "y_dn")
    calib_up = evaluate.calibration(probs, labels, "ens_up", "y_up")
    calib_dn = evaluate.calibration(probs, labels, "ens_dn", "y_dn")

    # ---- trading tests -------------------------------------------------
    detector = GoldenSwingDetector(combo_a_config())
    signals = detector.scan(states)
    span_days = (df.index[-1] - df.index[0]).total_seconds() / 86400.0
    full_years = span_days / 365.25
    oof_span = (df.index[probs.index[-1]] - df.index[probs.index[0]]) \
        .total_seconds() / 86400.0
    oof_years = max(oof_span / 365.25, 1e-9)
    gate = trading.gate_test(df, signals, probs, full_years, oof_years)
    standalone = trading.standalone_test(df, probs, atr, oof_years)
    control = trading.permutation_control(df, probs, atr, oof_years)
    from ._guard import atomic_write
    atomic_write(REPO_ROOT / "data" / "forecast_oof_probs.csv",
                 lambda tmp: probs.to_csv(tmp))

    oof_labels = labels.loc[probs.index]
    return ForecastRun(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        oof_bars=len(probs), oof_start_bar=int(probs.index[0]),
        base_rate_up=float(oof_labels["y_up"].mean()),
        base_rate_dn=float(oof_labels["y_dn"].mean()),
        auc=auc, quality_up=quality_up, quality_dn=quality_dn,
        calib_up=calib_up, calib_dn=calib_dn,
        gate=gate, standalone=standalone, control=control)


def _num(value):
    if type(value) not in (int, float):
        return None
    if type(value) is int and value.bit_length() > 63:
        return None  # huge int crashed float conversion
    import math
    return float(value) if math.isfinite(value) else None


def _bounded(value, lo, hi):
    """A finite number inside its possible range or absent
    (round8): AUC 99, win_rate 9999%, PF 1e308 and a
    negative max drawdown rendered as measurements."""
    v = _num(value)
    return v if v is not None and lo <= v <= hi else None


def _book_row(name: str, b: dict) -> str:
    # Exact stored numbers only (intel6c): a lying dict/float
    # or an injected name must not mint a book row.
    if type(b) is not dict:
        b = {}
    # Round12: dissent in an extra book wrapper suppresses
    # the row; honest planned_targets/session extras survive.
    if any(_dissent12({k: v}) for k, v in b.items()
           if k not in ("trades", "win_rate", "pf",
                        "return_pct", "max_dd_pct", "sharpe",
                        "avg_r", "avg_hold")):
        b = {}
    vals = {
        "trades": _bounded(b.get("trades"), 0, 10 ** 9),
        "win_rate": _bounded(b.get("win_rate"), 0, 100),
        "pf": _bounded(b.get("pf"), 0, 1e6),
        "return_pct": _bounded(
            b.get("return_pct"), -100, 1e6),
        "max_dd_pct": _bounded(b.get("max_dd_pct"), 0, 100),
        "sharpe": _bounded(b.get("sharpe"), -1e6, 1e6),
        "avg_r": _bounded(b.get("avg_r"), -1e6, 1e6)}
    label = name if type(name) is str and name.isprintable() \
        and len(name) <= 64 and not _secret12(name) \
        and not _phrase_dissent12(name) else "book"
    if any(v is None for v in vals.values()) or (
            vals["trades"] == 0 and any(
                vals[k] != 0 for k in (
                    "win_rate", "pf", "return_pct",
                    "max_dd_pct", "avg_r"))):
        # Zero trades with a dressed book is a contradiction
        # (round9), never a measurement.
        return f"| {label} | — | — | — | — | — | — | — |"
    return (f"| {label} | {int(vals['trades'])} | "
            f"{vals['win_rate']:.1f} | {vals['pf']:.2f} | "
            f"{vals['return_pct']:+.2f}% | "
            f"{vals['max_dd_pct']:.2f}% | {vals['sharpe']:.2f} | "
            f"{vals['avg_r']:+.3f} |")



def _count(value):
    return value if type(value) is int \
        and 0 <= value <= 10 ** 9 else None


def _stamp(value):
    """A sane stamp or a dash: arbitrary strings (tokens,
    markdown injection) never render as the data window."""
    if type(value) is not str or not 0 < len(value) <= 64:
        return "—"
    try:
        stamp = pd.Timestamp(value)
    except Exception:  # noqa: BLE001
        return "—"
    if pd.isna(stamp):
        return "—"
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    floor = pd.Timestamp("2000-01-01", tz="UTC")
    ceil = pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1)
    return value if floor <= stamp <= ceil else "—"


def _txt(value, allowed=()):
    """Closed-vocabulary label only: a printable token in
    the direction/model slot is not a measurement label."""
    return value if type(value) is str \
        and value in allowed else "—"


def _rows(frame):
    if type(frame) is not pd.DataFrame:
        return []
    # Round12: dissent in an extra frame column / attrs
    # wrapper suppresses the table; honest columns survive.
    if _dissent12(getattr(frame, "attrs", None)):
        return []
    _known = {"direction", "model", "auc", "n", "threshold",
              "alerts", "alert_rate_pct", "precision",
              "recall", "base_rate", "mean_pred", "empirical"}
    for col in frame.columns:
        if col in _known:
            continue
        if _claim_key12(col) or _phrase_dissent12(
                col if type(col) is str else ""):
            return []
        if any(type(v) is str and _phrase_dissent12(v)
               for v in frame[col].tolist()):
            return []
    return [row for _i, row in frame.iterrows()]


def build_report(r: ForecastRun) -> str:
    # Cross-field contradictions (round9): OOF rows cannot
    # exceed the bars they came from, base rates are
    # mutually exclusive, and a reversed window is no
    # window — dressed numbers render as absent.
    # Round12: snapshot gate/standalone/control before any
    # frame read, and dissent in an extra wrapper beside
    # them suppresses their books.  Honest extras survive.
    import copy as _copy
    def _snap(value):
        try:
            return _copy.deepcopy(value) \
                if type(value) is dict else {}
        except Exception:  # noqa: BLE001
            return {}
    _gate_in = _snap(getattr(r, "gate", None))
    _standalone_in = _snap(getattr(r, "standalone", None))
    _control_in = _snap(getattr(r, "control", None))
    if any(_dissent12(getattr(r, attr, None))
           for attr in ("meta", "detail", "execution")):
        _gate_in = _standalone_in = _control_in = {}
    if any(_dissent12({k: v}) for k, v in _gate_in.items()
           if k not in ("full_book", "oof_signals",
                        "plain_oof_book", "plain_oof_shadow",
                        "gated")):
        _gate_in = {}
    if any(_dissent12({k: v})
           for k, v in _standalone_in.items()
           if _num(k) is None):
        _standalone_in = {}
    if any(_dissent12({k: v}) for k, v in _control_in.items()
           if k not in ("threshold", "seeds",
                        "book_return_mean", "book_return_min",
                        "book_return_max", "book_pf_mean",
                        "shadow_avg_r_mean")):
        _control_in = {}
    _bars = _count(r.bars)
    _oof = _count(r.oof_bars)
    _oof_start = _count(r.oof_start_bar)
    if _bars is None or _oof is None or _oof > _bars:
        _oof = None
    if _bars is None or _oof_start is None \
            or _oof_start > _bars:
        _oof_start = None
    _base_up = _bounded(r.base_rate_up, 0, 1)
    _base_dn = _bounded(r.base_rate_dn, 0, 1)
    if _base_up is not None and _base_dn is not None \
            and _base_up + _base_dn > 1.0 + 1e-9:
        _base_up = _base_dn = None
    _start = _stamp(r.start)
    _end = _stamp(r.end)
    if _start != "—" and _end != "—":
        try:
            if pd.Timestamp(_start) > pd.Timestamp(_end):
                _start = _end = "—"
        except Exception:  # noqa: BLE001
            _start = _end = "—"
    L: list[str] = []
    L += ["# GoldenSwing — Ensemble ML Forecaster (Phase 6)", "",
          "## What was asked", "",
          "The owner's core want: *an ML that can forecast a big move "
          "in 3 days and alert me.*  This phase builds that forecaster "
          "and grades it the house way — walk-forward, embargoed, and "
          "against the detector it would sit next to.", "",
          "## Definition", "",
          "At each H1 bar t: P(big move up) / P(big move down), where a "
          "big move = favourable excursion reaching **2x ATR(t)** "
          "within the next **72 bars** BEFORE adverse excursion "
          "reaches **1x ATR(t)** (same-bar double touch = adverse "
          "wins; labels mutually exclusive; bars without a full "
          "72-bar window are unlabelled, never zero-filled).", "",
          "## Method", "",
          f"- Data: GC=F H1, {_bars or 0:,} bars, "
          f"{_start} → {_end} "
          "(same window as Phases 1-5).",
          "- Features: reader state + Combo-A feature families + "
          "detector opinion per bar, all causal (pure functions of "
          "the bar's MarketState).",
          "- Models: HistGradientBoosting, logistic regression "
          "(median-imputed, scaled, class-weighted), ExtraTrees — "
          "trained separately per direction; ensemble = probability "
          "mean.",
          "- Walk-forward: expanding window, first test block after "
          "5,000 bars, retrain every 500 bars. PURGE: a training row "
          "is admitted only if its 72-bar label window ends before "
          "the test block opens. No shuffled splits anywhere.",
          f"- Out-of-fold coverage: {_oof or 0:,} "
          f"bars (from bar {_oof_start or 0}).  "
          "Base rates on OOF rows: big-up "
          f"{100 * (_base_up or 0):.1f}%, big-down "
          f"{100 * (_base_dn or 0):.1f}% (so "
          "always-predict-base-rate has AUC 0.500 by "
          "construction).", "",
          "## Discrimination (AUC, out-of-fold)", "",
          "| Direction | Model | AUC | n |",
          "|---|---|---|---|"]
    _auc_rows = _rows(r.auc)
    _auc_keys = [(row.get("direction"), row.get("model"))
                 for row in _auc_rows]
    for row in _auc_rows:
        auc_v = _bounded(row.get("auc"), 0, 1)
        n_v = _count(row.get("n"))
        # Duplicate (direction, model) claims contradict
        # each other (round9); neither renders.  Four
        # decimals: 0.999999 dressed as AUC 1.000.
        if auc_v is None or n_v is None or _auc_keys.count(
                (row.get("direction"),
                 row.get("model"))) != 1:
            continue
        L.append(
            f"| {_txt(row.get('direction'), ('up', 'dn'))} | "
            f"{_txt(row.get('model'), ('gbm', 'logreg', 'extratrees', 'ensemble',
             'detector_score'))} | "
            # Truncated (round10): AUC 0.99996 printed
            # 1.0000 dressed perfection in print only.
            f"{int(auc_v * 10000) / 10000:.4f} | "
                 f"{n_v} |")
    L += ["", "## Alert quality (ensemble, out-of-fold)", "",
          "### Big move UP", "",
          "| P threshold | Alerts | Alert rate | Precision | Recall | Base rate |",
          "|---|---|---|---|---|---|"]
    for q in _rows(r.quality_up):
        vals = [_bounded(q.get("threshold"), 0, 1),
                _bounded(q.get("alert_rate_pct"), 0, 100),
                _bounded(q.get("precision"), 0, 1),
                _bounded(q.get("recall"), 0, 1),
                _bounded(q.get("base_rate"), 0, 1)]
        alerts = _count(q.get("alerts"))
        if alerts is None or any(v is None for v in vals) \
                or (_oof is not None and alerts > _oof):
            continue
        L.append(f"| {vals[0]:.1f} | {alerts} | "
                 f"{vals[1]:.1f}% | {vals[2]:.3f} | "
                 f"{vals[3]:.3f} | {vals[4]:.3f} |")
    L += ["", "### Big move DOWN", "",
          "| P threshold | Alerts | Alert rate | Precision | Recall | Base rate |",
          "|---|---|---|---|---|---|"]
    for q in _rows(r.quality_dn):
        vals = [_bounded(q.get("threshold"), 0, 1),
                _bounded(q.get("alert_rate_pct"), 0, 100),
                _bounded(q.get("precision"), 0, 1),
                _bounded(q.get("recall"), 0, 1),
                _bounded(q.get("base_rate"), 0, 1)]
        alerts = _count(q.get("alerts"))
        if alerts is None or any(v is None for v in vals) \
                or (_oof is not None and alerts > _oof):
            continue
        L.append(f"| {vals[0]:.1f} | {alerts} | "
                 f"{vals[1]:.1f}% | {vals[2]:.3f} | "
                 f"{vals[3]:.3f} | {vals[4]:.3f} |")
    L += ["", "## Calibration (ensemble, by predicted-probability decile)", "",
          "### UP — mean predicted vs empirical rate", "",
          "| n | Mean predicted | Empirical |", "|---|---|---|"]
    for c in _rows(r.calib_up):
        n_v = _count(c.get("n"))
        mp = _bounded(c.get("mean_pred"), 0, 1)
        emp = _bounded(c.get("empirical"), 0, 1)
        if n_v is None or mp is None or emp is None \
                or (_oof is not None and n_v > _oof):
            continue
        L.append(f"| {n_v} | {mp:.3f} | {emp:.3f} |")
    L += ["", "### DOWN", "", "| n | Mean predicted | Empirical |",
          "|---|---|---|"]
    for c in _rows(r.calib_dn):
        n_v = _count(c.get("n"))
        mp = _bounded(c.get("mean_pred"), 0, 1)
        emp = _bounded(c.get("empirical"), 0, 1)
        if n_v is None or mp is None or emp is None \
                or (_oof is not None and n_v > _oof):
            continue
        L.append(f"| {n_v} | {mp:.3f} | {emp:.3f} |")

    g = _gate_in
    L += ["", "## Trading test 1 — forecaster as a GATE on the detector", "",
          "Full-window plain Combo-A book (reproduction anchor; "
          "VALIDATION.md says 199 trades, PF 1.22, +25.62%):", "",
          "| Book | Trades | Win% | PF | Return | MaxDD | Sharpe | Avg R |",
          "|---|---|---|---|---|---|---|---|",
          _book_row("plain detector, full window", g.get("full_book")), "",
          f"Restricted to the {_count(g.get('oof_signals')) or 0} "
          "detector signals that "
          "fall in the out-of-fold region (the only fair arena for the "
          "gate):", "",
          "| Book | Trades | Win% | PF | Return | MaxDD | Sharpe | Avg R |",
          "|---|---|---|---|---|---|---|---|",
          _book_row("plain detector, OOF signals only",
                    g.get("plain_oof_book"))]
    gated = g.get("gated") if type(g.get("gated")) is dict else {}
    for th in sorted(k for k in gated
                     if _num(k) is not None and 0 < _num(k) <= 1):
        gt = gated[th] if type(gated[th]) is dict else {}
        if any(_dissent12({k: v}) for k, v in gt.items()
               if k not in ("kept", "dropped", "book",
                            "shadow", "dropped_shadow")):
            continue
        kept = _count(gt.get("kept")) or 0
        dropped = _count(gt.get("dropped")) or 0
        _signals = _count(g.get("oof_signals"))
        if _signals is not None \
                and kept + dropped > _signals:
            continue
        L.append(_book_row(
            f"gated @ P >= {_num(th):.1f} (kept {kept}, "
            f"dropped {dropped})", gt.get("book")))
        shadow = gt.get("shadow") \
            if type(gt.get("shadow")) is dict else {}
        dshadow = gt.get("dropped_shadow") \
            if type(gt.get("dropped_shadow")) is dict else {}
        s_r = _bounded(shadow.get("avg_r"), -1e6, 1e6)
        d_r = _bounded(dshadow.get("avg_r"), -1e6, 1e6)
        if s_r is None or d_r is None:
            continue
        L.append(
            f"Shadow grades @ {_num(th):.1f}: kept signals "
            f"avg R {s_r:+.3f} (n={_count(shadow.get('n')) or 0}) "
            f"vs dropped signals avg R {d_r:+.3f} "
            f"(n={_count(dshadow.get('n')) or 0}) — the gate "
            "ranks signals if kept > dropped.")
    L += ["", "## Trading test 2 — standalone alerts (no detector)", "",
          "Every ensemble alert (24-bar cooldown) traded directly on "
          "the label's geometry (stop 1x ATR, target 2x ATR) through "
          "the Phase-2 v2 exit machinery:", "",
          "| Threshold | Alerts | Simulated | Shadow avg R | Book trades | Book return | Book PF |",
          "|---|---|---|---|---|---|---|"]
    standalone = _standalone_in
    for th in sorted(k for k in standalone
                     if _num(k) is not None and 0 < _num(k) <= 1):
        st = standalone[th] \
            if type(standalone[th]) is dict else {}
        if any(_dissent12({k: v}) for k, v in st.items()
               if k not in ("alerts", "simulated", "shadow",
                            "book")):
            continue
        shadow = st.get("shadow") \
            if type(st.get("shadow")) is dict else {}
        book = st.get("book") \
            if type(st.get("book")) is dict else {}
        vals = [_bounded(shadow.get("avg_r"), -1e6, 1e6),
                _bounded(book.get("return_pct"), -100, 1e6),
                _bounded(book.get("pf"), 0, 1e6)]
        if any(v is None for v in vals):
            continue
        L.append(
            f"| {_num(th):.1f} | {_count(st.get('alerts')) or 0} | "
            f"{_count(st.get('simulated')) or 0} | "
            f"{vals[0]:+.3f} (n={_count(shadow.get('n')) or 0}) | "
            f"{_count(book.get('trades')) or 0} | "
            f"{vals[1]:+.2f}% | {vals[2]:.2f} |")
    c = _control_in
    c_vals = {
        "threshold": _bounded(c.get("threshold"), 0, 1),
        "book_return_mean": _bounded(
            c.get("book_return_mean"), -100, 1e6),
        "book_return_min": _bounded(
            c.get("book_return_min"), -100, 1e6),
        "book_return_max": _bounded(
            c.get("book_return_max"), -100, 1e6),
        "book_pf_mean": _bounded(c.get("book_pf_mean"), 0, 1e6),
        "shadow_avg_r_mean": _bounded(
            c.get("shadow_avg_r_mean"), -1e6, 1e6)}
    if c and all(v is not None for v in c_vals.values()) \
            and _count(c.get("seeds")) is not None:
        L += ["", "## Trading test 3 — permutation control (the null)",
              "",
              "The standalone book trades the label's own barrier "
              "geometry, so a control is mandatory: the (P_up, P_dn) "
              "pairs are permuted across out-of-fold bars (same score "
              "distribution, timing destroyed) and the standalone "
              f"book @ {c_vals['threshold']:.1f} is re-run over "
              f"{_count(c.get('seeds'))} seeds.", "",
              "- Shuffled-alert book return: mean "
              f"{c_vals['book_return_mean']:+.2f}% (range "
              f"{c_vals['book_return_min']:+.2f}% … "
              f"{c_vals['book_return_max']:+.2f}%), mean PF "
              f"{c_vals['book_pf_mean']:.2f}, shadow avg R "
              f"{c_vals['shadow_avg_r_mean']:+.3f}.",
              f"- Real-alert book @ {c_vals['threshold']:.1f} "
              "(from test 2) — see the standalone table above.",
              "- Real minus shuffled is the part of the standalone "
              "result attributable to WHEN the model fires, as opposed "
              "to the geometry it fires into.  The verdict below "
              "reads them together."]
    return "\n".join(L) + "\n"


def main() -> None:
    # CLI argv degenerate (round12): unknown flags (an
    # --allow-live / secret phrase) were silently ignored
    # while the report ran and wrote.  No arguments are
    # defined; any argument refuses, naming none of it.
    import sys
    if len(sys.argv) > 1:
        raise SystemExit("usage: forecast run (no arguments)")
    r = run()
    report = build_report(r)
    out = REPO_ROOT / "FORECAST.md"
    from ._guard import atomic_write_text
    atomic_write_text(out, report)
    print(report)
    print(f"[written to {out}]")


if __name__ == "__main__":
    main()
