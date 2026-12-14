"""Lazy matplotlib loader (perf13).

matplotlib is a render-time dependency only; importing it at module
load taxed every cold start that touched charts (alerts -> charts)
~0.8s.  First render loads it with the Agg backend pinned before
pyplot import, exactly as the old top-level imports did.
"""
from __future__ import annotations

_plt = None
_patches = None


def plt():
    global _plt, _patches
    if _plt is None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as _pyplot
        from matplotlib import patches

        _plt, _patches = _pyplot, patches
    return _plt


def rect(*args, **kwargs):
    plt()
    return _patches.Rectangle(*args, **kwargs)


def fancy_box(*args, **kwargs):
    plt()
    return _patches.FancyBboxPatch(*args, **kwargs)
