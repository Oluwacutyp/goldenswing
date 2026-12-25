"""Perf round14 closer slice C: forecast/feed/finite caches.

MTF last-row cache must not bypass build validation or serve a
mutable poisoned row; container dissent in mappingproxy/deque/
namespace dress must judge; finite seam must not trust forged
numpy-module claims or lying containers.  Honest paths survive.
"""
from collections import deque
from types import MappingProxyType, SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing import finite as F
from goldenswing.feed import _dissent as D
from goldenswing.forecast import mtf as M

SECRET = "password=" + "zzq" + "123456789xyz"


def _h1(n=120):
    idx = pd.date_range("2026-12-20", periods=n, freq="1h",
                        tz="UTC")
    c = np.linspace(4000.0, 4120.0, n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2,
         "close": c + 1, "volume": 10.0}, index=idx)


def test_honest_last_row_and_copy_isolation():
    M._LAST_ROW_CACHE.update(fingerprint=None, row=None)
    row = M.last_mtf_row({"H1": _h1()})
    assert len(row) == 1
    cols = list(row.columns)
    row.columns = list(reversed(cols))
    again = M.last_mtf_row({"H1": _h1()})
    assert list(again.columns) == cols


def test_empty_dup_column_frame_not_served_from_cache():
    M._LAST_ROW_CACHE.update(fingerprint=None, row=None)
    M.last_mtf_row({"H1": _h1()})
    empty = pd.DataFrame(columns=["close", "close"])
    with pytest.raises((ValueError, Exception)):
        M.last_mtf_row({"H1": _h1(), "H4": empty})


def test_subclass_frame_not_served_from_cache():
    class Sub(pd.DataFrame):
        @property
        def _constructor(self):
            return Sub
    M._LAST_ROW_CACHE.update(fingerprint=None, row=None)
    M.last_mtf_row({"H1": _h1()})
    with pytest.raises((ValueError, Exception)):
        M.last_mtf_row({"H1": Sub(_h1())})


def test_attrs_dissent_not_served_from_cache():
    M._LAST_ROW_CACHE.update(fingerprint=None, row=None)
    M.last_mtf_row({"H1": _h1()})
    bad = _h1()
    bad.attrs = {"note": "feed disconnected", "complete": False}
    with pytest.raises((ValueError, Exception)):
        M.last_mtf_row({"H1": bad})


@pytest.mark.parametrize("cell", [
    MappingProxyType({"complete": False}),
    deque(["feed disconnected"]),
    SimpleNamespace(complete=False),
    {"complete": False}.keys(),
])
def test_container_dissent_judged(cell):
    assert D.nested_dissent(cell, lambda s: s.lower()) is True


def test_finite_forged_numpy_claim_refused():
    class Claim:
        __module__ = "numpy"

        def item(self):
            return 100.0
    assert F.clamp_finite(Claim(), 0, 10, 0) == 0.0
    assert F.finite_or(Claim(), 0) == 0.0


def test_sanitize_lying_containers_and_secret_text():
    class EvilDict(dict):
        def items(self):
            return [("ok", 1)]
    out = F.sanitize_finite(EvilDict(secret=SECRET, verdict="FAIL"))
    assert "zzq123456789xyz" not in repr(out)

    class EvilList(list):
        def __iter__(self):
            return iter(["ok"])
    out = F.sanitize_finite(EvilList(["feed disconnected"]))
    assert out == ["feed disconnected"]

    class Iso:
        def isoformat(self):
            return SECRET
    assert "zzq123456789xyz" not in repr(
        F.sanitize_finite({"note": Iso()}))

    class EvilInt(int):
        def __repr__(self):
            return SECRET
    out = F.sanitize_finite({"n": EvilInt(1)})
    assert type(out["n"]) is int
    assert "zzq123456789xyz" not in repr(out)
