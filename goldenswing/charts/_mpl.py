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
from decimal import Decimal
from fractions import Fraction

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
    """One finite exact-numeric patch dimension: an arbitrary
    ``__float__`` or lying float subclass is not geometry."""
    if type(x) not in (int, float, Decimal, Fraction):
        # numpy scalars without importing numpy at module load
        mod = type(x).__module__
        if mod != "numpy" or type(x).__name__ in ("bool_", "object_"):
            raise ValueError(f"patch dimension is not a number: {x!r}")
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(
            f"patch dimension is not a number: {x!r}") from None
    if not math.isfinite(v) or abs(v) >= 1e15:
        raise ValueError(f"patch dimension is not finite: {x!r}")
    return v


def _check_patch_args(args):
    """(xy, width, height) with finite, non-negative geometry.

    A NaN/inf or negative-size rectangle renders as nothing (or
    flipped) while the chart claims the zone was drawn — the
    corrupt geometry is refused at construction, never drawn."""
    if len(args) < 3:
        raise ValueError("patch needs (xy, width, height)")
    xy = args[0]
    if type(xy) not in (list, tuple) or len(xy) != 2:
        raise ValueError(f"patch xy is not a pair: {xy!r}")
    clean_xy = (_finite_dim(xy[0]), _finite_dim(xy[1]))
    width, height = _finite_dim(args[1]), _finite_dim(args[2])
    if width < 0 or height < 0:
        raise ValueError("patch width/height must be non-negative")
    return (clean_xy, width, height) + tuple(args[3:])


def _check_patch_kwargs(kwargs):
    """Numeric patch kwargs must be finite and in range: a NaN
    alpha / inf linewidth is an invisible or axis-poisoning
    patch the chart still claims."""
    for key in ("alpha", "linewidth", "zorder", "mutation_scale"):
        if key in kwargs and kwargs[key] is not None:
            v = _finite_dim(kwargs[key])
            if key == "alpha" and not 0.0 <= v <= 1.0:
                raise ValueError("patch alpha outside 0-1")
            if key in ("linewidth", "mutation_scale") and v < 0:
                raise ValueError(f"patch {key} must be non-negative")
            kwargs[key] = v
    return kwargs


def rect(*args, **kwargs):
    plt()
    return _patches.Rectangle(*_check_patch_args(args),
                              **_check_patch_kwargs(kwargs))


def fancy_box(*args, **kwargs):
    plt()
    return _patches.FancyBboxPatch(*_check_patch_args(args),
                                   **_check_patch_kwargs(kwargs))
