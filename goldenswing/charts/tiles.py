"""Shared bento furniture for the chart image organ.

The tile theme + drawing primitives both PNG cards use — the
daily recap (charts/recap.py) and the desk card (charts/desk.py)
— so the two renderers can never drift apart in ink, tile shape
or the unavailable-value language.  The charts' honesty contract
lives here too: :func:`unavailable` is the ONLY way a missing
value is drawn (a dash + the reason in words, never a fabricated
number standing in for an unread one).

Number hierarchy (design absorption, Magic UI's Number Ticker as
a typography rule): the hero figure is the largest thing on the
card, supporting stats step down in fixed ratio, and there is
exactly ONE accent treatment per image — each renderer spends it
on its P&L figure's sign colour.
"""
from __future__ import annotations

import math

from ._mpl import fancy_box as _fancy_box
from ._mpl import rect as _rect

#: The classic chart theme (charts/engine.py) + tile neutrals.
BG = "#ffffff"
TILE = "#f7f8fa"
EDGE = "#e6e8ee"
TEXT = "#131722"
MUTED = "#6e7686"
UP = "#26a69a"
DOWN = "#ef5350"
BAR_IDLE = "#9aa3b2"
MONO = "DejaVu Sans Mono"


def _num(x):
    """Exact finite measurement or None: bool/str/huge absent.
    Subclass __float__ lies read the exact underlying value."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        v = float(int.__int__(x)) if isinstance(x, int) \
            else float.__float__(x)
    except OverflowError:
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _coord(x, default=0.0):
    v = _num(x)
    return v if v is not None and -10.0 <= v <= 10.0 else default


def tile(ax, x: float, y: float, w: float, h: float) -> None:
    """One rounded bento tile at axes fraction (x, y, w, h)."""
    x, y = _coord(x), _coord(y)
    w, h = _coord(w, 0.1), _coord(h, 0.1)
    ax.add_patch(_fancy_box(
        (x, y), w, h,
        boxstyle="round,pad=0,rounding_size=0.012",
        linewidth=1.0, edgecolor=EDGE, facecolor=TILE))


def tile_label(ax, x: float, y: float, text: str) -> None:
    """A tile's small caps label, top-left inside the tile."""
    ax.text(_coord(x), _coord(y),
            str.__str__(text)[:256]
            if isinstance(text, str) else "",
            fontsize=11, fontweight="bold",
            color=MUTED, ha="left", va="top")


def unavailable(ax, cx: float, cy: float, reason: str, *,
                value_size: float = 26) -> None:
    """An unread value's tile body: a dash + the reason in words.

    Never a number: a value the caller could not read is not 0,
    and the tile says why instead of dressing the gap up.
    """
    cx, cy = _coord(cx, 0.5), _coord(cy, 0.5)
    size = _num(value_size)
    size = size if size is not None and 1 <= size <= 200 else 26
    ax.text(cx, cy + 0.045, "—", fontsize=size, fontweight="bold",
            family=MONO, color=MUTED, ha="center", va="center")
    ax.text(cx, cy - 0.075,
            str.__str__(reason)[:256]
            if isinstance(reason, str) else "",
            fontsize=10.5,
            color=MUTED, ha="center", va="center")


def drawdown_bar(ax, *, x0: float, x1: float, y: float, h: float,
                 drawdown: float, limit: float, halted: bool) -> None:
    """The drawdown-vs-daily-halt bar: grey track, fill up to the
    halt tick standing at ``x1``.

    The fill stays the idle grey while the day has room; it turns
    red only when the halt is breached or active — inside this
    tile red means the halt, nowhere else (the image's one accent
    is spent on the P&L sign).  ``drawdown`` / ``limit`` are
    fractions (0.212 vs a 0.15 limit).
    """
    x0, x1, y, h = (_coord(x0), _coord(x1, 1.0),
                    _coord(y), _coord(h, 0.05))
    dd, lim = _num(drawdown), _num(limit)
    if dd is None or dd < 0 or lim is None or lim <= 0:
        ax.text((x0 + x1) / 2, y + h / 2,
                "— drawdown unavailable", fontsize=10.5,
                color=MUTED, ha="center", va="center")
        return
    halted = halted is True
    frac = max(0.0, min(1.0, dd / lim)) if lim > 0 else 0.0
    breached = lim > 0 and dd >= lim
    bar_color = DOWN if (breached or halted) else BAR_IDLE
    ax.add_patch(_rect((x0, y), x1 - x0, h,
                           facecolor=EDGE, edgecolor="none"))
    if frac > 0:
        ax.add_patch(_rect((x0, y), (x1 - x0) * frac, h,
                               facecolor=bar_color, edgecolor="none"))
    ax.plot([x1, x1], [y - 0.012, y + h + 0.012],
            color=DOWN, linewidth=1.6)
    ax.text(x1, y + h + 0.028, "HALT", fontsize=8.5,
            fontweight="bold", color=DOWN, ha="center", va="bottom")


def target_bar(ax, *, x0: float, x1: float, y: float, h: float,
               pct: float, tick_label: str = "TARGET") -> None:
    """The month-target progress bar: grey track, grey fill up to
    the TARGET tick standing at ``x1`` — the drawdown bar's
    grammar, in neutral ink.  Red inside these cards means the
    halt and only the halt, and the image's one accent is already
    spent on the P&L sign, so a target bar never colours.

    ``pct`` is the signed, unclamped progress percent; only the
    FILL fraction clamps to the track (a bar cannot exceed its
    own length, and a negative month fills nothing) — the number
    beside the bar carries the truth, overshoot included.
    """
    x0, x1, y, h = (_coord(x0), _coord(x1, 1.0),
                    _coord(y), _coord(h, 0.05))
    pct_v = _num(pct)
    if pct_v is None:
        ax.text((x0 + x1) / 2, y + h / 2,
                "— target unavailable", fontsize=10.5,
                color=MUTED, ha="center", va="center")
        return
    tick_label = str.__str__(tick_label)[:64] \
        if isinstance(tick_label, str) else ""
    frac = max(0.0, min(1.0, pct_v / 100.0))
    ax.add_patch(_rect((x0, y), x1 - x0, h,
                           facecolor=EDGE, edgecolor="none"))
    if frac > 0:
        ax.add_patch(_rect((x0, y), (x1 - x0) * frac, h,
                               facecolor=BAR_IDLE, edgecolor="none"))
    ax.plot([x1, x1], [y - 0.010, y + h + 0.010],
            color=MUTED, linewidth=1.6)
    if tick_label:
        ax.text(x1, y + h + 0.024, tick_label, fontsize=8,
                fontweight="bold", color=MUTED, ha="center",
                va="bottom")
