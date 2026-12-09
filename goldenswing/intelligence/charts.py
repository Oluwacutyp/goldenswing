"""Canonical chart specs, renderer, and deterministic visual QA
(blueprint §7.3, §7.4).

A chart spec is built from the SAME canonical analysis objects the
reader produced — the renderer never invents a fact.  Every overlay
is an exact object in DATA coordinates (time and price), never a
screen-pixel guess.  The thesis annotation says what formed, what
triggered, what confirms, and what invalidates.

Visual QA (§7.4) is DETERMINISTIC: it checks that every annotation
matches the exact event time/price (no lookahead, no misaligned
overlay) against the canonical bar data.  A vision model is NOT the
judge and never replaces these checks.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .data import to_utc
from .timeframe import TimeframeState

OVERLAY_KINDS = ("swing_high", "swing_low", "level", "entry", "stop",
                 "target", "touch", "annotation")


@dataclass
class Overlay:
    """One annotation in data coordinates (exact bar time + price)."""
    kind: str
    timestamp: pd.Timestamp
    price: float
    label: str
    source: str          # the analysis object that produced it

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "timestamp": pd.Timestamp(self.timestamp).isoformat(),
            "price": self.price,
            "label": self.label,
            "source": self.source,
        }


@dataclass
class ChartSpec:
    """One timeframe's chart: candles + overlays + provenance."""
    timeframe: str
    as_of: pd.Timestamp
    candles: list = field(default_factory=list)  # [{ts,open,high,low,close}]
    overlays: list = field(default_factory=list)  # [Overlay]
    title: str = ""
    provenance: str = ""
    image_path: str | None = None

    def as_dict(self) -> dict:
        return {
            "timeframe": self.timeframe,
            "as_of": pd.Timestamp(self.as_of).isoformat(),
            "candles": self.candles,
            "overlays": [o.as_dict() for o in self.overlays],
            "title": self.title,
            "provenance": self.provenance,
            "image_path": self.image_path,
        }


def build_chart_spec(symbol: str, timeframe: str, as_of: pd.Timestamp,
                     frame: pd.DataFrame, state: TimeframeState,
                     overlays: list[Overlay] | None = None,
                     n_candles: int = 60) -> ChartSpec:
    """Build a chart spec from the canonical frame + snapshot.
    Overlays default to the timeframe's own swings and levels
    (exact bar time + price, sourced from the reader)."""
    as_of = to_utc(as_of)
    view = frame.tail(n_candles)
    candles = [{
        "ts": idx.isoformat(), "open": float(r["open"]),
        "high": float(r["high"]), "low": float(r["low"]),
        "close": float(r["close"]),
    } for idx, r in view.iterrows()]
    ovs: list[Overlay] = []
    for s in state.swings:
        kind = "swing_high" if s["kind"] == "high" else "swing_low"
        ovs.append(Overlay(
            kind=kind, timestamp=s["ts"], price=s["price"],
            label=f"{timeframe} swing {s['kind']} {s['price']:.2f}",
            source=f"{timeframe} reader pivot-window 3"))
    for lv in state.levels[:4]:
        ovs.append(Overlay(
            kind="level", timestamp=lv["ts"], price=lv["price"],
            label=f"{timeframe} {lv['kind']} {lv['price']:.2f}",
            source=f"{timeframe} reader swing levels"))
    ovs.extend(overlays or [])
    title = (f"{symbol} {timeframe} — {state.structure}/{state.regime} "
             f"as of {as_of}")
    return ChartSpec(
        timeframe=timeframe, as_of=as_of, candles=candles, overlays=ovs,
        title=title, provenance=state.provenance)


def render_chart(spec: ChartSpec, path: str) -> str:
    """Render the spec to a PNG with matplotlib.  All geometry is
    drawn from the spec's data coordinates (bar time + price)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    times = [pd.Timestamp(c["ts"]) for c in spec.candles]
    opens = [c["open"] for c in spec.candles]
    highs = [c["high"] for c in spec.candles]
    lows = [c["low"] for c in spec.candles]
    closes = [c["close"] for c in spec.candles]
    fig, ax = plt.subplots(figsize=(10, 5))
    for t, o, h, l, c in zip(times, opens, highs, lows, closes):
        color = "#1a7f37" if c >= o else "#c0392b"
        ax.plot([t, t], [l, h], color=color, linewidth=1)
        ax.plot([t, t], [o, c], color=color, linewidth=4,
                solid_capstyle="butt")
    for ov in spec.overlays:
        if ov.kind == "swing_high":
            ax.plot(ov.timestamp, ov.price, marker="v", color="#7d3c98",
                    markersize=9)
        elif ov.kind == "swing_low":
            ax.plot(ov.timestamp, ov.price, marker="^", color="#2874a6",
                    markersize=9)
        elif ov.kind in ("entry", "stop", "target"):
            color = {"entry": "#1a7f37", "stop": "#c0392b",
                     "target": "#1a7f37"}[ov.kind]
            style = "--" if ov.kind == "entry" else "-"
            ax.axhline(ov.price, color=color, linestyle=style,
                       linewidth=1.2)
            ax.text(times[-1], ov.price, f" {ov.label}", color=color,
                    fontsize=8, va="center")
        elif ov.kind == "level":
            ax.axhline(ov.price, color="#7f8c8d", linestyle=":",
                       linewidth=0.8)
    ax.set_title(spec.title, fontsize=11)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)
    spec.image_path = path
    return path


@dataclass
class VisualQAReport:
    passed: bool
    checked: int
    failures: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"passed": self.passed, "checked": self.checked,
                "failures": list(self.failures)}


def visual_qa(bundle) -> VisualQAReport:
    """Deterministic visual QA (§7.4): every annotation must match
    the exact event time/price in the canonical bar data.  Checks:
    (1) no overlay timestamp is after the bundle as_of (lookahead);
    (2) swing overlays match the bar's exact high/low at that time;
    (3) entry/stop/target/level overlays sit inside the visible
    price range and name a source; (4) every overlay has a source.
    Returns a report; a vision model is never consulted."""
    failures: list[str] = []
    checked = 0
    as_of = to_utc(bundle.as_of)
    for tf, spec in bundle.charts.items():
        frame = bundle.frames[tf]
        lo = min(c["low"] for c in spec.candles)
        hi = max(c["high"] for c in spec.candles)
        for ov in spec.overlays:
            checked += 1
            tag = f"{tf}:{ov.kind}@{ov.timestamp}"
            if to_utc(ov.timestamp) > as_of:
                failures.append(f"{tag} is after as_of (lookahead)")
                continue
            if not ov.source:
                failures.append(f"{tag} has no source")
            if ov.kind == "swing_high":
                if ov.timestamp not in frame.index:
                    failures.append(f"{tag} is not a real bar time")
                elif abs(float(frame.loc[ov.timestamp, "high"])
                         - ov.price) > 0.01:
                    failures.append(
                        f"{tag} price {ov.price} != bar high "
                        f"{float(frame.loc[ov.timestamp, 'high'])}")
            elif ov.kind == "swing_low":
                if ov.timestamp not in frame.index:
                    failures.append(f"{tag} is not a real bar time")
                elif abs(float(frame.loc[ov.timestamp, "low"])
                         - ov.price) > 0.01:
                    failures.append(
                        f"{tag} price {ov.price} != bar low "
                        f"{float(frame.loc[ov.timestamp, 'low'])}")
            elif (ov.kind in ("entry", "stop", "target", "level")
                  and not (lo - 1.0 <= ov.price <= hi + 1.0)):
                failures.append(
                    f"{tag} price {ov.price} outside visible "
                    f"range [{lo:.2f}, {hi:.2f}]")
    return VisualQAReport(passed=not failures, checked=checked,
                          failures=failures)
