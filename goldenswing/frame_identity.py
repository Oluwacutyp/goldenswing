"""Content identity for frame caches (cache-identity lane
2026-12-13).

The recycling class: a cache keyed by ``id(df)`` serves a dead
frame's data to a new frame that recycled the id; a cache keyed
by a weak fingerprint (length + last stamp / edge prices) serves
one frame's data to a different frame that shares the edges —
same length and last bar, different interior (a revised forming
bar, corrected history, another symbol on the same clock).  Both
shapes shipped live (OB frame cache, scan-states, market-states,
unregistered reads, census, FrameAtr).

The seam: a cache key is a content hash of exactly what the
cached value was computed from — index, column names/dtypes and
values.  A hit is then exact by construction: any bar revised,
appended or swapped changes the key.  Unhashable input returns
None and the caller must not cache (compute fresh), never a
shared fallback key.

Hashing is O(n) vectorized bytes — milliseconds on live-sized
frames, against featurization/prep costs orders larger.  Where a
per-bar caller needs O(1) (FrameAtr), identity with a strong
reference is the fast path and this hash is the identity-miss
path; never id() alone.
"""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd


def _update(h, label: str, data: bytes) -> None:
    h.update(label.encode("utf-8"))
    h.update(len(data).to_bytes(8, "little"))
    h.update(data)


def _series_bytes(series: pd.Series) -> bytes:
    dtype = series.dtype
    if isinstance(dtype, pd.DatetimeTZDtype) or \
            pd.api.types.is_datetime64_any_dtype(dtype):
        return pd.DatetimeIndex(series).as_unit("ns").asi8.tobytes()
    if pd.api.types.is_numeric_dtype(dtype) or \
            pd.api.types.is_bool_dtype(dtype):
        return np.asarray(series.to_numpy()).tobytes()
    return pd.util.hash_pandas_object(
        series, index=False).to_numpy().tobytes()


def frame_content_key(frame, columns=None) -> str | None:
    """Exact content hash of a frame (index + selected columns),
    or None when the frame cannot be hashed — the caller then
    computes fresh and caches nothing."""
    try:
        if frame is None or not isinstance(frame, pd.DataFrame):
            return None
        wanted = None if columns is None else set(columns)
        h = hashlib.blake2b(digest_size=16)
        _update(h, "shape", repr(frame.shape).encode("utf-8"))
        index = frame.index
        _update(h, "index-type", type(index).__name__.encode("utf-8"))
        _update(h, "index-tz",
                str(getattr(index, "tz", None)).encode("utf-8"))
        # Resolution: asi8 is in resolution units — a 2023
        # second-resolution frame collided with a 1970 ns one.
        _update(h, "index-dtype", str(index.dtype).encode("utf-8"))
        if isinstance(index, pd.DatetimeIndex):
            _update(h, "index",
                    index.as_unit("ns").asi8.tobytes())
        else:
            _update(h, "index", pd.util.hash_pandas_object(
                index).to_numpy().tobytes())
        seen = set()
        for pos, col in enumerate(frame.columns):
            if wanted is not None and col not in wanted:
                continue
            seen.add(col)
            series = frame.iloc[:, pos]
            _update(h, f"col:{col!r}", str(series.dtype).encode("utf-8"))
            _update(h, f"val:{col!r}", _series_bytes(series))
        if wanted is not None and not wanted <= seen:
            return None  # a named input column is absent
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None


def frames_content_key(frames: dict) -> str | None:
    """Exact content hash of a {tf: frame} dict.  Missing, None
    and empty frames are distinct markers; any present frame
    that cannot be hashed voids the key (None = do not cache)."""
    try:
        if not isinstance(frames, dict):
            return None
        h = hashlib.blake2b(digest_size=16)
        for tf in sorted(frames, key=str):
            frame = frames[tf]
            if frame is None:
                _update(h, f"tf:{tf!r}", b"none")
                continue
            key = frame_content_key(frame)
            if key is None:
                return None
            _update(h, f"tf:{tf!r}", key.encode("utf-8"))
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None


def arrays_content_key(*arrays) -> str | None:
    """Exact content hash of numeric arrays (lengths + float64
    bytes), or None when an array is not numeric."""
    try:
        h = hashlib.blake2b(digest_size=16)
        for i, arr in enumerate(arrays):
            raw = np.asarray(arr)
            if np.iscomplexobj(raw):
                return None  # float() silently dropped imag
            a = np.asarray(arr, dtype=float)
            _update(h, f"arr{i}:{a.shape}:{raw.dtype}",
                    a.tobytes())
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None
