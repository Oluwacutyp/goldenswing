"""Lazy matplotlib loader (perf13).

matplotlib is a render-time dependency only; importing it at module
load taxed every cold start that touched charts (alerts -> charts)
~0.8s.  First render loads it with the Agg backend pinned before
pyplot import, exactly as the old top-level imports did.
"""
from __future__ import annotations

import math
import sys
import threading

_plt = None
_patches = None
_LOCK = threading.Lock()


def plt():
    global _plt, _patches
    if _plt is None:
        with _LOCK:
            if _plt is None:
                import matplotlib

                # Pin Agg only before pyplot exists: calling
                # use() after another thread/module loaded pyplot
                # raises (or silently switches a live backend).
                if "matplotlib.pyplot" not in sys.modules:
                    matplotlib.use("Agg")
                import matplotlib.pyplot as _pyplot
                from matplotlib import patches

                _plt, _patches = _pyplot, patches
    return _plt


def _finite_dim(x) -> float:
    """One finite non-bool, non-string patch dimension."""
    if isinstance(x, bool) or type(x).__name__ == "bool_" \
            or x is None or isinstance(x, (str, bytes)):
        raise ValueError(f"patch dimension is not a number: {x!r}")
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(
            f"patch dimension is not a number: {x!r}") from None
    if not math.isfinite(v):
        raise ValueError(f"patch dimension is not finite: {x!r}")
    return v


def _check_patch_args(args):
    """(xy, width, height) with finite geometry, else ValueError.

    A NaN/inf rectangle renders as nothing (or poisons the axis
    transform) while the chart claims the zone was drawn — the
    corrupt geometry is refused at construction, never drawn.
    """
    if len(args) < 3:
        raise ValueError("patch needs (xy, width, height)")
    xy = args[0]
    if not isinstance(xy, (list, tuple)) or len(xy) != 2:
        raise ValueError(f"patch xy is not a pair: {xy!r}")
    clean_xy = (_finite_dim(xy[0]), _finite_dim(xy[1]))
    return (clean_xy, _finite_dim(args[1]),
            _finite_dim(args[2])) + tuple(args[3:])


def rect(*args, **kwargs):
    plt()
    return _patches.Rectangle(*_check_patch_args(args), **kwargs)


def fancy_box(*args, **kwargs):
    plt()
    return _patches.FancyBboxPatch(*_check_patch_args(args), **kwargs)
