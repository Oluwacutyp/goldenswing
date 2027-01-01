#!/usr/bin/env python3
"""Phase-7 demo: real signals -> charts -> outbox alerts.

Runs the production detector config (Combo A {relstr, volume, phases}
+ Phase-2 flags) over the cached 2y GC=F H1 series, then:

- renders the best Golden signal in all 4 chart styles -> samples/
- pushes 3 Golden signals through the AlertService with BOTH senders
  forced to OFFLINE OUTBOX mode (credentials are stripped from the
  environment for this process — nothing is sent anywhere)

Run:  python3 scripts/alert_demo.py
"""
import argparse
import math
import os
import re
import stat
import sys
from pathlib import Path

# The demo is offline BY DESIGN: main() strips any ambient alert
# credentials for the demo run so the senders fall back to the
# outbox instead of really sending.  Importing this module must
# not mutate the process environment (composed runs import it).
_CREDENTIAL_VARS = (
    "GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_CHAT_ID",
    "GS_TELEGRAM_ALERT_CHAT_IDS", "GS_SMTP_HOST", "GS_SMTP_PORT",
    "GS_SMTP_USER", "GS_SMTP_PASSWORD", "GS_ALERT_EMAIL_TO",
    "GS_ALERT_OUTBOX", "GS_TELEGRAM_OWNER_ID",
    "GS_TELEGRAM_BOT_USERNAME")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from goldenswing import charts  # noqa: E402
from goldenswing.alerts import AlertService, EmailSender, TelegramSender  # noqa: E402
from goldenswing.backtest.ablation import P2_FLAGS  # noqa: E402
from goldenswing.backtest.data import load_gold_h1, load_peers  # noqa: E402
from goldenswing.backtest.validation import COMBO_A  # noqa: E402
from goldenswing.features.engine import FeatureEngine  # noqa: E402
from goldenswing.golden.detector import DetectorConfig, GoldenSwingDetector  # noqa: E402
from goldenswing.reader.reader import MarketReader  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SAMPLES = REPO / "samples"
OUTBOX = SAMPLES / "outbox"


def _sample_path(style) -> Path:
    """Chart sample path for a registered style.  A style
    spelling with separators/traversal ("../../victim") wrote
    the render outside samples/; only a plain identifier is a
    style name."""
    if type(style) is not str or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]*", style):
        raise ValueError(f"unreadable chart style: {style!r}")
    return SAMPLES / f"chart_{style}.png"


def forecast_note_for(signal, probs: pd.DataFrame | None) -> charts.ForecastNote | None:
    """Ensemble context from the Phase-6 OOF probabilities, if the
    signal bar has an out-of-fold row."""
    if probs is None or type(signal.index) is not int \
            or signal.index not in probs.index:
        return None
    if probs.columns.duplicated().any() \
            or probs.index.duplicated().any():
        # Duplicate ens_up columns / duplicate bar rows make
        # the probability ambiguous, never a forecast note.
        return None
    if type(signal.direction) is not int \
            or signal.direction not in (1, -1):
        return None
    col = "ens_up" if signal.direction == 1 else "ens_dn"
    if col not in probs.columns:
        return None
    series = probs[col].dropna()
    series = series[[type(v).__module__ in ("builtins", "numpy")
                     and type(v).__name__ in (
                         "int", "float", "int64", "float64")
                     and math.isfinite(float(v))
                     and 0.0 <= float(v) <= 1.0
                     for v in series]]
    if len(series) == 0:
        return None
    raw_p = probs.loc[signal.index, col]
    if type(raw_p).__module__ not in ("builtins", "numpy") \
            or type(raw_p).__name__ not in (
                "int", "float", "int64", "float64"):
        # A string/Decimal/np.bool_ prob claiming a number
        # is type dress, not ensemble evidence (scripts9c).
        return None
    try:
        p = float(raw_p)
    except (TypeError, ValueError, OverflowError):
        return None
    # A NaN/inf/out-of-range ensemble prob is absent evidence,
    # never a rendered forecast note.
    if not math.isfinite(p) or not 0.0 <= p <= 1.0:
        return None
    rank = float((series <= p).mean() * 100.0)
    if not math.isfinite(rank):
        return None
    word = "up" if signal.direction == 1 else "down"
    return charts.ForecastNote(
        prob_direction=p, rank_pct=rank,
        text=f"ensemble 3-day big-{word}-move prob")



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile16)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv: list[str] | None = None) -> int:
    _ap = _Parser(allow_abbrev=False,
        description="Phase-7 alert demo (offline outbox).")
    _ap.parse_args(_argv_guard(
        _ap, argv if argv is not None else []))
    saved = {var: os.environ.pop(var, None)
             for var in _CREDENTIAL_VARS}
    try:
        return _main_inner()
    finally:
        for var, value in saved.items():
            if value is None:
                # Exact restore: a credential the demo itself
                # set must not leak into the caller's env.
                os.environ.pop(var, None)
            else:
                os.environ[var] = value


def _main_inner() -> int:
    if SAMPLES.is_symlink() or OUTBOX.is_symlink():
        # Rendering/alerting through a symlinked samples/outbox
        # dir overwrites whatever the link names.
        print("samples/outbox path is a symlink — refusing")
        return 1
    SAMPLES.mkdir(parents=True, exist_ok=True)
    if SAMPLES.is_symlink() or not SAMPLES.is_dir():
        print("samples path is not a real directory — refusing")
        return 1
    df = load_gold_h1()
    peers = load_peers()
    if df is None or len(df) == 0:
        print("no bars loaded — demo cannot proceed")
        return 1
    print(f"bars: {len(df)}  {df.index[0]} .. {df.index[-1]}")

    states = MarketReader().read(df)
    engine = FeatureEngine()
    fsets = engine.compute(df, states, peers)
    if len(states) != len(df) or len(fsets) != len(states):
        # zip() would silently truncate to the shortest and the
        # demo would chart a misaligned state as the signal's.
        print(f"state/feature length mismatch: bars={len(df)} "
              f"states={len(states)} fsets={len(fsets)}")
        return 1
    for s, fs in zip(states, fsets):
        s.features = fs

    detector = GoldenSwingDetector(DetectorConfig(
        emit_floor=35.0, golden_threshold=60.0,
        feature_families=COMBO_A, **P2_FLAGS))
    signals = detector.scan(states)
    golden = [s for s in signals if s.is_golden
              and type(s.index) is int
              and 0 <= s.index < len(states)
              and type(s.direction) is int
              and s.direction in (1, -1)
              and isinstance(s.score, (int, float))
              and not isinstance(s.score, bool)
              and math.isfinite(float(s.score))]
    print(f"signals: {len(signals)}  golden: {len(golden)}")
    if not golden:
        print("no golden signals — demo cannot proceed")
        return 1

    probs = None
    probs_path = REPO / "data" / "forecast_oof_probs.csv"
    if probs_path.is_file() and not probs_path.is_symlink():
        try:
            probs = pd.read_csv(probs_path, index_col=0)
        except Exception as exc:  # noqa: BLE001 - optional context
            print(f"forecast probs unreadable ({exc}); "
                  "continuing without the forecast note")
            probs = None

    # ---- 4 style samples from the highest-scoring golden signal -----
    best = max(golden, key=lambda s: s.score)
    print(f"best signal: bar {best.index} {best.timestamp} "
          f"dir {best.direction:+d} score {best.score:.0f} ({best.kind})")
    if not charts.STYLES:
        print("no chart styles registered — demo cannot proceed")
        return 1
    for style in charts.STYLES:
        try:
            path = _sample_path(style)
        except ValueError as exc:
            print(f"sample style refused: {exc}")
            return 1
        if path.is_symlink():
            print(f"sample path is a symlink — refusing: {path}")
            return 1
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and (not stat.S_ISREG(mode)
                                 or os.lstat(path).st_nlink > 1):
            # FIFO blocks the render; a hardlink render writes
            # through into the victim file's other name.
            print(f"sample path is not a plain file — "
                  f"refusing: {path}")
            return 1
        charts.render_to_file(
            path, df, states[best.index], best, style=style,
            features=fsets, forecast=forecast_note_for(best, probs),
            mode="swing")
        if not path.is_file() or path.stat().st_size == 0:
            print(f"sample [{style}] was not written: {path}")
            return 1
        print(f"  sample [{style}]: {path} ({path.stat().st_size} bytes)")

    # ---- 3 alerts through the service (outbox mode) ------------------
    picks = [golden[int(f * (len(golden) - 1))] for f in (0.2, 0.55, 0.9)]
    picks = sorted({s.index: s for s in picks}.values(),
                   key=lambda s: s.index)
    service = AlertService(
        senders=[TelegramSender(outbox_dir=OUTBOX),
                 EmailSender(outbox_dir=OUTBOX)],
        cooldown_bars=24)  # default chart_style="signal" (phone-first)
    suppressed = 0
    delivered = 0
    for sig in picks:
        alert = service.process(
            df, states[sig.index], sig, instrument="XAUUSD", mode="swing",
            features=fsets, forecast=forecast_note_for(sig, probs))
        if alert is None:
            suppressed += 1
            print(f"  alert bar {sig.index}: SUPPRESSED by cooldown")
            continue
        results = list(alert.send_results or [])
        if not results or any(type(r.mode) is not str
                              or r.mode != "outbox"
                              for r in results):
            # The demo is offline by design: a live "sent" mode
            # (or no send result at all) is a failed demo, not
            # a delivered alert.
            print(f"  alert bar {sig.index}: NOT offline-outbox "
                  f"({[(r.channel, r.mode) for r in results]})")
            return 1
        delivered += 1
        modes = ", ".join(f"{r.channel}={r.mode}"
                          f"({'sent' if r.delivered else 'outbox'})"
                          for r in results)
        print(f"  alert {alert.alert_id} bar {sig.index} "
              f"score {sig.score:.0f}: {modes}")
    contents = sorted(p.name for p in OUTBOX.iterdir()) \
        if OUTBOX.is_dir() else []
    print(f"\noutbox contents: {contents}")
    if suppressed or not delivered:
        print(f"demo incomplete: {delivered} alert(s) produced, "
              f"{suppressed} suppressed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
